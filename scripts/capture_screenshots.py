"""Capture the README screenshots (Phase 11) with headless Edge or Chrome.

    backend\\.venv\\Scripts\\python scripts\\capture_screenshots.py

- Needs a built frontend (`npm run build`), the seeded database, Ollama running and the demo
  password in .env (SEED_DEMO_PASSWORD). The password is read from settings, never printed.
- Starts its own server (SERVE_FRONTEND=true) on a TEMPORARY COPY of data/app.db and
  data/chroma, so the conversations and tickets it creates never touch your real data.
- Drives the browser over the DevTools protocol with `websockets`, which uvicorn already
  installs: no Playwright or Selenium dependency.
- Writes PNG files to docs/screenshots/. All data shown is synthetic seed data.
"""

import argparse
import base64
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import httpx
from websockets.sync.client import connect

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
OUT = REPO / "docs" / "screenshots"
BROWSERS = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
]


class Page:
    """Minimal DevTools-protocol client for one tab."""

    def __init__(self, ws_url: str) -> None:
        self.ws = connect(ws_url, max_size=50_000_000)
        self.next_id = 0

    def call(self, method: str, **params: object) -> dict:
        self.next_id += 1
        self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.next_id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def js(self, expression: str) -> object:
        result = self.call("Runtime.evaluate", expression=expression, awaitPromise=True)
        return result.get("result", {}).get("value")

    def goto(self, url: str, settle: float = 1.5) -> None:
        self.call("Page.navigate", url=url)
        deadline = time.time() + 15
        while time.time() < deadline and self.js("document.readyState") != "complete":
            time.sleep(0.2)
        time.sleep(settle)  # let React fetch and render

    def wait_for(self, expression: str, timeout: float = 60) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.js(f"Boolean({expression})"):
                return
            time.sleep(0.3)
        raise TimeoutError(expression)

    def shot(self, name: str) -> None:
        height = self.js("Math.min(document.documentElement.scrollHeight, 1600)") or 900
        self.call(
            "Emulation.setDeviceMetricsOverride",
            width=1280,
            height=int(height),
            deviceScaleFactor=1,
            mobile=False,
        )
        time.sleep(0.3)
        data = self.call("Page.captureScreenshot", format="png")["data"]
        (OUT / f"{name}.png").write_bytes(base64.b64decode(data))
        print(f"  saved docs/screenshots/{name}.png")
        self.call(
            "Emulation.setDeviceMetricsOverride",
            width=1280,
            height=900,
            deviceScaleFactor=1,
            mobile=False,
        )


def wait_http(url: str, timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise TimeoutError(url)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8010)
    args = ap.parse_args()

    from app.core.config import get_settings

    settings = get_settings()
    if settings.seed_demo_password is None:
        print("SEED_DEMO_PASSWORD is not set in .env")
        return 1
    password = settings.seed_demo_password.get_secret_value()
    if not (settings.frontend_dist_dir / "index.html").is_file():
        print("Build the frontend first: cd frontend; npm run build")
        return 1
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if browser is None:
        print("Edge or Chrome not found")
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="csa_shots_"))
    db_path = work / "app.db"
    src = Path(settings.database_url.removeprefix("sqlite:///"))
    # A consistent copy even while WAL files exist: use SQLite's online backup.
    with sqlite3.connect(src) as a, sqlite3.connect(db_path) as b:
        a.backup(b)
    shutil.copytree(settings.chroma_dir, work / "chroma")

    base = f"http://127.0.0.1:{args.port}"
    env = {
        **os.environ,
        "SERVE_FRONTEND": "true",
        "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
        "CHROMA_DIR": str(work / "chroma"),
        "SYNC_WORKER_ENABLED": "false",
    }
    server = subprocess.Popen(  # noqa: S603 (fixed argument list, no user input)
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--port",
            str(args.port),
            "--log-level",
            "warning",
        ],
        cwd=REPO / "backend",
        env=env,
    )
    profile = work / "browser-profile"
    chrome = subprocess.Popen(  # noqa: S603 (fixed argument list, no user input)
        [
            str(browser),
            "--headless=new",
            "--remote-debugging-port=9333",
            f"--user-data-dir={profile}",
            "--window-size=1280,900",
            "--no-first-run",
            "--disable-extensions",
            "about:blank",
        ],
    )
    try:
        wait_http(f"{base}/api/health")
        wait_http("http://127.0.0.1:9333/json/version")
        tabs = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list"))
        page = Page(next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"])
        page.call("Page.enable")
        page.call(
            "Emulation.setDeviceMetricsOverride",
            width=1280,
            height=900,
            deviceScaleFactor=1,
            mobile=False,
        )

        def token(email: str) -> str:
            r = httpx.post(f"{base}/api/auth/login", json={"email": email, "password": password})
            r.raise_for_status()
            return r.json()["access_token"]

        def login_as(email: str) -> None:
            page.goto(f"{base}/login", settle=0.5)
            page.js(f"sessionStorage.setItem('csa_token', {json.dumps(token(email))})")

        print("login page")
        page.goto(f"{base}/login")
        page.shot("01-login")

        print("customer conversation (uses the local model, ~10-20 s)")
        alice = token("alice@example.com")
        h = {"Authorization": f"Bearer {alice}"}
        orders = httpx.get(f"{base}/api/orders", headers=h, timeout=30).json()
        number = orders[0]["order_number"]
        conv = None
        for text in [
            f"Where is my order {number}?",
            "How long do refunds take to reach my original payment method?",
            "Do you accept cryptocurrency?",
        ]:
            body = {"message": text, **({"conversation_id": conv} if conv else {})}
            r = httpx.post(f"{base}/api/chat", json=body, headers=h, timeout=120)
            r.raise_for_status()
            conv = r.json()["conversation_id"]
        login_as("alice@example.com")
        page.goto(f"{base}/chat")
        page.js("document.querySelector('[aria-label=Conversations] button')?.click()")
        time.sleep(2)
        page.shot("02-customer-chat")
        page.goto(f"{base}/orders")
        page.shot("03-customer-orders")

        print("escalation: fraud report creates an urgent ticket")
        bob = {"Authorization": f"Bearer {token('bob@example.com')}"}
        r = httpx.post(
            f"{base}/api/chat",
            json={"message": "There's a charge on my card from you that I never made"},
            headers=bob,
            timeout=120,
        )
        r.raise_for_status()

        print("staff views")
        login_as("agent@example.com")
        page.goto(f"{base}/staff/tickets")
        page.shot("04-staff-ticket-queue")
        agent_h = {"Authorization": f"Bearer {token('agent@example.com')}"}
        queue = httpx.get(f"{base}/api/staff/tickets", headers=agent_h, timeout=30).json()
        if queue:
            page.goto(f"{base}/staff/tickets/{queue[0]['ticket_number']}")
            page.shot("05-staff-ticket-detail")

        print("admin views")
        login_as("admin@example.com")
        for path, name in [
            ("/admin", "06-admin-dashboard"),
            ("/admin/kb", "07-admin-knowledge-base"),
            ("/admin/audit", "08-admin-audit-log"),
        ]:
            page.goto(f"{base}{path}", settle=2.5)
            page.shot(name)
        page.ws.close()
    finally:
        chrome.terminate()
        server.terminate()
        for proc in (chrome, server):
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
