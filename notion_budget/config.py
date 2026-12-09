"""Settings: secrets from .env, behaviour from config.yaml."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import dotenv_values, set_key, unset_key

ACCESS_TOKEN_PREFIX = "PLAID_ACCESS_TOKEN_"


class ConfigError(Exception):
    pass


def project_root() -> Path:
    """Directory holding .env, config.yaml and data/. Override with BUDGET_SYNC_HOME."""
    env = os.environ.get("BUDGET_SYNC_HOME")
    return Path(env).expanduser().resolve() if env else Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    root: Path
    plaid_client_id: str
    plaid_secret: str
    plaid_env: str
    plaid_country_codes: list[str]
    plaid_redirect_uri: str | None
    notion_token: str
    notion_database_id: str
    access_tokens: dict[str, str]  # item_id -> access_token
    notion_balances_database_id: str = ""
    notion_budgets_database_id: str = ""
    config: dict[str, Any] = field(default_factory=dict)

    @property
    def env_path(self) -> Path:
        return self.root / ".env"

    @property
    def state_path(self) -> Path:
        return self.root / "data" / "state.json"

    def require_plaid(self) -> None:
        missing = [n for n, v in (("PLAID_CLIENT_ID", self.plaid_client_id),
                                  ("PLAID_SECRET", self.plaid_secret)) if not v]
        if missing:
            raise ConfigError(f"Missing {', '.join(missing)} in {self.env_path}")
        if self.plaid_env not in ("sandbox", "production"):
            raise ConfigError(f"PLAID_ENV must be 'sandbox' or 'production', got {self.plaid_env!r}")

    def require_notion(self, need_database: bool = True) -> None:
        if not self.notion_token:
            raise ConfigError(f"Missing NOTION_TOKEN in {self.env_path}")
        if need_database and not self.notion_database_id:
            raise ConfigError(
                f"Missing NOTION_DATABASE_ID in {self.env_path} "
                "(or run `budget-sync notion create-db --parent <page>`)"
            )

    # --- writing secrets back to .env -------------------------------------
    def save_env(self, key: str, value: str) -> None:
        _ensure_private_file(self.env_path)
        set_key(str(self.env_path), key, value, quote_mode="never")
        _ensure_private_file(self.env_path)

    def remove_env(self, key: str) -> None:
        if self.env_path.exists():
            unset_key(str(self.env_path), key)

    def save_access_token(self, item_id: str, access_token: str) -> None:
        self.save_env(ACCESS_TOKEN_PREFIX + item_id, access_token)
        self.access_tokens[item_id] = access_token

    def remove_access_token(self, item_id: str) -> None:
        self.remove_env(ACCESS_TOKEN_PREFIX + item_id)
        self.access_tokens.pop(item_id, None)


def _ensure_private_file(path: Path) -> None:
    if not path.exists():
        path.touch()
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def load_yaml_config(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"Config file not found: {path}")
    with path.open() as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return data


def default_config_path(root: Path) -> Path:
    """config.local.yaml (your personal, gitignored settings) wins over the shared config.yaml."""
    local = root / "config.local.yaml"
    return local if local.exists() else root / "config.yaml"


def load_settings(root: Path | None = None, config_path: Path | None = None) -> Settings:
    root = root or project_root()
    # .env first, real environment variables override it (handy for CI/one-off runs)
    values: dict[str, str] = {k: v or "" for k, v in dotenv_values(root / ".env").items()}
    values.update({k: v for k, v in os.environ.items()
                   if k.startswith(("PLAID_", "NOTION_"))})

    tokens = {k[len(ACCESS_TOKEN_PREFIX):]: v for k, v in values.items()
              if k.startswith(ACCESS_TOKEN_PREFIX) and v}

    plaid_env = (values.get("PLAID_ENV") or "sandbox").strip().lower()
    # Per-environment secret (PLAID_SECRET_SANDBOX / PLAID_SECRET_PRODUCTION) wins over PLAID_SECRET.
    plaid_secret = values.get(f"PLAID_SECRET_{plaid_env.upper()}") or values.get("PLAID_SECRET", "")

    return Settings(
        root=root,
        plaid_client_id=values.get("PLAID_CLIENT_ID", ""),
        plaid_secret=plaid_secret,
        plaid_env=plaid_env,
        plaid_country_codes=[c.strip().upper() for c in
                             (values.get("PLAID_COUNTRY_CODES") or "US").split(",") if c.strip()],
        plaid_redirect_uri=values.get("PLAID_REDIRECT_URI") or None,
        notion_token=values.get("NOTION_TOKEN", ""),
        notion_database_id=values.get("NOTION_DATABASE_ID", ""),
        access_tokens=tokens,
        notion_balances_database_id=values.get("NOTION_BALANCES_DATABASE_ID", ""),
        notion_budgets_database_id=values.get("NOTION_BUDGETS_DATABASE_ID", ""),
        config=load_yaml_config(config_path or default_config_path(root)),
    )
