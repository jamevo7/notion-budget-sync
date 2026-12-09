"""Tiny local web server that runs Plaid Link so you can connect a bank.

Only binds to 127.0.0.1. The public token is exchanged server-side and the
access token is written to .env; it never reaches the browser.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

log = logging.getLogger(__name__)

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connect a bank — Notion Budget Sync</title>
<script src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"></script>
<style>
  body { font: 16px/1.5 system-ui, sans-serif; max-width: 34rem; margin: 4rem auto; padding: 0 1rem; color: #222; }
  button { font: inherit; padding: .7rem 1.4rem; border-radius: .5rem; border: 0; background: #111; color: #fff; cursor: pointer; }
  button:disabled { opacity: .5; cursor: default; }
  #status { margin-top: 1.5rem; white-space: pre-wrap; }
  .ok { color: #116329; } .err { color: #b42318; }
</style></head>
<body>
<h1>Connect a bank</h1>
<p>Environment: <strong>__ENV__</strong>. You'll be taken through Plaid to log in to your bank.
   Your login details go to Plaid, never to this app.</p>
<button id="go" disabled>Connect</button>
<div id="status"></div>
<script>
const nonce = "__NONCE__";
const status = (msg, cls) => { const s = document.getElementById("status"); s.textContent = msg; s.className = cls || ""; };
async function post(path, body) {
  const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json", "X-Nonce": nonce}, body: JSON.stringify(body || {})});
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || r.statusText);
  return data;
}
(async () => {
  try {
    const isOAuthReturn = window.location.href.includes("oauth_state_id=");
    const {link_token} = await post("/api/link_token");
    const handler = Plaid.create({
      token: link_token,
      receivedRedirectUri: isOAuthReturn ? window.location.href : undefined,
      onSuccess: async (public_token, metadata) => {
        status("Saving connection…");
        try {
          const res = await post("/api/exchange", {public_token, institution: metadata.institution});
          status("Connected " + (res.institution || "bank") + ". You can close this tab — the terminal will finish up.", "ok");
          document.getElementById("go").disabled = true;
        } catch (e) { status("Error: " + e.message, "err"); }
      },
      onExit: (err) => { if (err) status("Plaid Link exited: " + (err.display_message || err.error_message || err.error_code), "err"); },
    });
    const btn = document.getElementById("go");
    btn.disabled = false;
    btn.onclick = () => handler.open();
    if (isOAuthReturn) handler.open();
  } catch (e) { status("Error: " + e.message, "err"); }
})();
</script>
</body></html>
"""


def run_link_server(
    *,
    create_link_token: Callable[[], str],
    exchange: Callable[[str, dict | None], str | None],
    env: str,
    port: int = 8765,
    open_browser: bool = True,
) -> None:
    """Serve the Link page until one bank has been connected (or Ctrl-C)."""
    nonce = secrets.token_urlsafe(16)
    done = threading.Event()
    page = PAGE.replace("__NONCE__", nonce).replace("__ENV__", env)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            log.debug("link server: " + fmt, *args)

        def _json(self, code: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            if self.path.split("?")[0] not in ("/", "/oauth-return"):
                self.send_error(404)
                return
            data = page.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:  # noqa: N802
            if self.headers.get("X-Nonce") != nonce:
                self._json(403, {"error": "bad nonce"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._json(400, {"error": "invalid JSON"})
                return
            try:
                if self.path == "/api/link_token":
                    self._json(200, {"link_token": create_link_token()})
                elif self.path == "/api/exchange":
                    name = exchange(body["public_token"], body.get("institution"))
                    self._json(200, {"institution": name})
                    done.set()
                else:
                    self._json(404, {"error": "not found"})
            except Exception as exc:
                log.error("Link server error: %s", exc)
                self._json(500, {"error": str(exc)})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://localhost:{port}/"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"Open {url} to connect your bank (Ctrl-C to cancel).")
    if open_browser:
        webbrowser.open(url)
    try:
        while not done.wait(0.5):
            pass
    except KeyboardInterrupt:
        print("\nCancelled.")
    finally:
        server.shutdown()
        server.server_close()
