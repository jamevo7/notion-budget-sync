"""Install/remove a recurring sync job (launchd on macOS, cron elsewhere)."""

from __future__ import annotations

import platform
import plistlib
import re
import shlex
import subprocess
import sys
from pathlib import Path

LABEL = "com.notion-budget-sync"
CRON_MARKER = "# notion-budget-sync"


def parse_interval(text: str) -> int:
    """'30m', '6h', '1d', '3600' → seconds (minimum 15 minutes)."""
    m = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", text.lower())
    if not m:
        raise ValueError(f"Can't parse interval {text!r}; use e.g. 30m, 6h, 1d")
    seconds = int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if seconds < 900:
        raise ValueError("Interval must be at least 15m (Plaid only refreshes a few times a day)")
    return seconds


def sync_command(root: Path) -> list[str]:
    return [sys.executable, "-m", "notion_budget", "sync"]


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def calendar_hours(interval: int) -> list[int] | None:
    """Clock hours to run at when the interval is a whole number of hours dividing 24
    (e.g. 6h -> [0, 6, 12, 18]); otherwise None."""
    if interval % 3600 or 24 % (interval // 3600):
        return None
    return list(range(0, 24, interval // 3600))


def build_plist(root: Path, interval: int) -> bytes:
    logs = root / "logs"
    schedule: dict = {}
    hours = calendar_hours(interval)
    if hours:
        # Clock times, not a countdown: StartInterval's timer pauses while a laptop sleeps,
        # whereas a missed StartCalendarInterval run fires as soon as the Mac wakes.
        schedule["StartCalendarInterval"] = [{"Hour": h, "Minute": 0} for h in hours]
    else:
        schedule["StartInterval"] = interval
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": sync_command(root),
        "WorkingDirectory": str(root),
        "EnvironmentVariables": {"BUDGET_SYNC_HOME": str(root), "PYTHONUNBUFFERED": "1"},
        **schedule,
        "RunAtLoad": True,
        "StandardOutPath": str(logs / "sync.log"),
        "StandardErrorPath": str(logs / "sync.log"),
        "ProcessType": "Background",
        "Umask": 0o077,  # logs and state files are readable by you only
    })


def cron_line(root: Path, interval: int) -> str:
    minutes = max(interval // 60, 15)
    if minutes < 60:
        spec = f"*/{minutes} * * * *"
    elif minutes < 1440:
        spec = f"0 */{minutes // 60} * * *"
    else:
        spec = "0 8 * * *"
    cmd = " ".join(shlex.quote(p) for p in sync_command(root))
    log = shlex.quote(str(root / "logs" / "sync.log"))
    return (f"{spec} cd {shlex.quote(str(root))} && BUDGET_SYNC_HOME={shlex.quote(str(root))} "
            f"{cmd} >> {log} 2>&1 {CRON_MARKER}")


def _crontab() -> str:
    res = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return res.stdout if res.returncode == 0 else ""


def _write_crontab(text: str) -> None:
    subprocess.run(["crontab", "-"], input=text, text=True, check=True)


def install(root: Path, interval: int) -> str:
    (root / "logs").mkdir(mode=0o700, exist_ok=True)
    (root / "logs").chmod(0o700)
    if platform.system() == "Darwin":
        path = plist_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["launchctl", "unload", str(path)], capture_output=True)
        path.write_bytes(build_plist(root, interval))
        subprocess.run(["launchctl", "load", "-w", str(path)], check=True)
        hours = calendar_hours(interval)
        when = (f"at {', '.join(f'{h:02d}:00' for h in hours)} (missed runs catch up on wake)"
                if hours else f"every {interval // 60} min of awake time")
        return f"Installed launchd job {LABEL} ({path}); runs {when}."
    lines = [l for l in _crontab().splitlines() if CRON_MARKER not in l]
    lines.append(cron_line(root, interval))
    _write_crontab("\n".join(lines) + "\n")
    return "Installed cron job: " + lines[-1]


def uninstall() -> str:
    if platform.system() == "Darwin":
        path = plist_path()
        if not path.exists():
            return "No launchd job installed."
        subprocess.run(["launchctl", "unload", "-w", str(path)], capture_output=True)
        path.unlink()
        return f"Removed launchd job {LABEL}."
    current = _crontab()
    kept = [l for l in current.splitlines() if CRON_MARKER not in l]
    if len(kept) == len(current.splitlines()):
        return "No cron job installed."
    _write_crontab("\n".join(kept) + ("\n" if kept else ""))
    return "Removed cron job."


def status() -> str:
    if platform.system() == "Darwin":
        if not plist_path().exists():
            return "Not scheduled."
        res = subprocess.run(["launchctl", "list", LABEL], capture_output=True, text=True)
        plist = plistlib.loads(plist_path().read_bytes())
        state = "loaded" if res.returncode == 0 else "installed but not loaded"
        if plist.get("StartCalendarInterval"):
            when = "at " + ", ".join(f"{e['Hour']:02d}:00" for e in plist["StartCalendarInterval"])
        else:
            when = f"every {plist.get('StartInterval', 0) // 60} min of awake time"
        return f"launchd job {LABEL} {state}; runs {when}. Logs: logs/sync.log"
    lines = [l for l in _crontab().splitlines() if CRON_MARKER in l]
    return ("Scheduled: " + lines[0]) if lines else "Not scheduled."
