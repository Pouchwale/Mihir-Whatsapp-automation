"""Local launcher for the PouchWale Order Status Bot. Started by run.bat (double-click).

Checks, in order, and fixes what it can:
  1. the libraries in backend/.venv match backend/requirements.txt (installs them when not)
  2. backend/.env exists (copied from .env.example the first time)
  3. the dashboard is built (it is in the repository; built with npm only when missing or --build)
  4. a free port, starting at 8000 (another program may already use it)
Then it starts the server on THIS computer only (127.0.0.1) and opens the browser once the server
actually answers. Ctrl+C or closing the window stops it.

  run.bat --dev      reload automatically when a .py file changes (for development)
  run.bat --lan      let other computers on your network open it too (asks nothing; be careful)
  run.bat --port N   use port N
  run.bat --build    rebuild the dashboard first (after changing dashboard/src; needs Node.js)
  run.bat --export   pack settings + data + keys into a zip, for moving to another PC
  run.bat --no-browser
"""
from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
DASHBOARD = ROOT / "dashboard"
STATIC_INDEX = BACKEND / "app" / "static" / "admin" / "index.html"
REQUIREMENTS = BACKEND / "requirements.txt"
STAMP = BACKEND / ".venv" / ".requirements.sha256"


def say(msg: str = "") -> None:
    print(msg, flush=True)


def step(msg: str) -> None:
    say(f"  - {msg}")


def check_python() -> None:
    if not (3, 11) <= sys.version_info[:2] <= (3, 13):
        say(f"This environment runs Python {sys.version.split()[0]}; the bot needs 3.11 - 3.13 (3.12 recommended).")
        say(r"Delete the folder backend\.venv and double-click run.bat again.")
        sys.exit(1)


def ensure_libraries() -> None:
    want = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    have = STAMP.read_text().strip() if STAMP.exists() else ""
    if have == want:
        step("libraries: up to date")
        return
    step("libraries: installing (first run, or requirements.txt changed) - this takes a few minutes ...")
    pip = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(REQUIREMENTS)]
    if subprocess.call(pip) != 0:
        say("\nInstalling the libraries failed (see above). Check the internet connection and run it again.")
        sys.exit(1)
    STAMP.write_text(want)
    step("libraries: installed")


def ensure_env() -> None:
    env = BACKEND / ".env"
    if env.exists():
        step("settings: backend\\.env found")
        return
    shutil.copyfile(BACKEND / ".env.example", env)
    step("settings: created backend\\.env from .env.example (development mode, WhatsApp simulated)")


def ensure_dashboard(force: bool) -> None:
    """The built dashboard is part of the repository, so normally there is nothing to do. It is built
    when it is missing, or on request (run.bat --build) after changing dashboard/src."""
    if STATIC_INDEX.exists() and not force:
        step("dashboard: built")
        return
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        if STATIC_INDEX.exists():
            step("dashboard: --build asked for, but Node.js is not installed - using the existing build")
            return
        say("\nThe dashboard is not built and Node.js is not installed. Install Node.js from nodejs.org and run")
        say("this again, or copy backend\\app\\static\\admin from a machine where it is built.")
        sys.exit(1)
    step("dashboard: building ...")
    if not (DASHBOARD / "node_modules").exists():
        if subprocess.call([npm, "install", "--no-audit", "--no-fund"], cwd=DASHBOARD) != 0:
            sys.exit("npm install failed (see above).")
    if subprocess.call([npm, "run", "build"], cwd=DASHBOARD) != 0:
        if STATIC_INDEX.exists():
            step("dashboard: build failed - using the previous build")
            return
        sys.exit("The dashboard build failed (see above).")
    step("dashboard: built")


def port_free(port: int, host: str) -> bool:
    for addr in {host, "0.0.0.0", "127.0.0.1"}:  # something on 0.0.0.0 blocks 127.0.0.1 too, and vice versa
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE if hasattr(socket, "SO_EXCLUSIVEADDRUSE") else socket.SO_REUSEADDR, 1)
            try:
                s.bind((addr, port))
            except OSError:
                return False
    return True


def pick_port(wanted: int | None, host: str) -> int:
    if wanted:
        if not port_free(wanted, host):
            sys.exit(f"Port {wanted} is already in use by another program. Choose another: run.bat --port 8080")
        return wanted
    for port in list(range(8000, 8011)) + [8080, 8765, 8888]:
        if port_free(port, host):
            return port
    sys.exit("No free port between 8000 and 8010. Close another server, or choose one: run.bat --port 9000")


def lan_addresses() -> list[str]:
    """This PC's addresses on the local network (what other computers type)."""
    found: set[str] = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; it only picks the outgoing interface
            found.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    return sorted(a for a in found if not a.startswith(("127.", "169.254.")))


def wait_and_open(url: str, proc: subprocess.Popen, open_browser: bool, lan_port: int | None = None) -> None:
    deadline = time.time() + 90
    while time.time() < deadline and proc.poll() is None:
        try:
            with urllib.request.urlopen(url + "/health", timeout=2) as r:
                if r.status == 200:
                    say("")
                    say("=" * 66)
                    say(f"  READY:  {url}/admin/")
                    if lan_port:
                        for ip in lan_addresses():
                            say(f"  Other computers on this network: http://{ip}:{lan_port}/admin/")
                    say("  First time? The page asks you to create the owner account with")
                    say("  the ADMIN_KEY from backend\\.env.")
                    say("  In development mode the admins' sign-in codes are printed in")
                    say("  this window (look for otp_dev_console ... code=123456).")
                    say("  Close this window or press Ctrl+C to stop the server.")
                    say("=" * 66)
                    say("")
                    if open_browser:
                        webbrowser.open(url + "/admin/")
                    return
        except Exception:  # noqa: BLE001 - not up yet
            pass
        time.sleep(0.5)


# ---------------- moving to another PC ----------------
# Your settings, data and keys are NOT on GitHub (on purpose). export_for_new_pc.bat packs them into
# one zip; put that zip in the project folder on the other PC and double-click run.bat.
BUNDLE_FILES = (".env", "order_bot.db", ".secret_key")


def _sqlite_path() -> Path | None:
    """Where the local SQLite database is, per backend/.env (None when it is MySQL / PostgreSQL)."""
    url = ""
    env = BACKEND / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip().startswith("DATABASE_URL="):
                url = line.split("=", 1)[1].strip().strip('"').strip("'")
    url = url or "sqlite+aiosqlite:///./order_bot.db"
    if not url.startswith("sqlite"):
        return None
    raw = url.split(":///", 1)[1]
    path = Path(raw)
    return path if path.is_absolute() else (BACKEND / raw).resolve()


def export_bundle() -> None:
    import sqlite3
    import zipfile

    say("")
    say("Packing your settings, data and keys for another PC ...")
    stamp = time.strftime("%Y%m%d-%H%M")
    out = ROOT / f"transfer-bundle-{stamp}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in (".env", ".secret_key"):
            f = BACKEND / name
            if f.exists():
                z.write(f, name)
                step(f"added backend\\{name}")
        db = _sqlite_path()
        if db is None:
            step("database: MySQL / PostgreSQL (a server) - nothing to copy, the other PC connects to it")
        elif db.exists():
            tmp = ROOT / f".bundle-{stamp}.db"
            src, dst = sqlite3.connect(db), sqlite3.connect(tmp)
            src.backup(dst)  # a consistent copy, even while the bot is running
            dst.close()
            src.close()
            z.write(tmp, "order_bot.db")
            tmp.unlink()
            step(f"added the database ({db.stat().st_size // 1024} KB)")
        else:
            step("database: none yet - the other PC starts with sample data")
    say("")
    say("=" * 66)
    say(f"  Saved: {out}")
    say("  It holds your PASSWORDS and KEYS. Move it by USB stick or a private")
    say("  drive - never email it, never put it on GitHub. Delete it when done.")
    say("  On the other PC: put it in the project folder, double-click run.bat.")
    say("=" * 66)


def import_bundle() -> None:
    """A transfer-bundle-*.zip in the project folder: offer to bring it in (once)."""
    import zipfile

    bundles = sorted(ROOT.glob("transfer-bundle-*.zip"))
    if not bundles:
        return
    z_path = bundles[-1]
    has_data = (BACKEND / ".env").exists() or (BACKEND / "order_bot.db").exists()
    say("")
    say(f"Found {z_path.name} (settings and data from another PC).")
    if has_data:
        say("This PC already has settings / data. They will be moved to backend\\before-import-... first.")
    try:
        answer = input("Import it now? [Y/n] ").strip().lower()
    except EOFError:
        answer = "y" if not has_data else "n"
    if answer not in ("", "y", "yes"):
        step("bundle: skipped (it stays in the folder; delete it if you do not need it)")
        return
    keep = BACKEND / f"before-import-{time.strftime('%Y%m%d-%H%M%S')}"
    with zipfile.ZipFile(z_path) as z:
        names = [n for n in z.namelist() if n in BUNDLE_FILES]
        if not names:
            step("bundle: it holds none of the expected files - skipped")
            return
        for name in names:
            target = BACKEND / name
            for extra in ("", "-wal", "-shm") if name.endswith(".db") else ("",):
                old = Path(str(target) + extra)
                if old.exists():
                    keep.mkdir(exist_ok=True)
                    shutil.move(str(old), keep / old.name)
            with z.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            step(f"bundle: imported backend\\{name}")
    done = z_path.with_suffix(".zip.imported")
    z_path.rename(done)
    step(f"bundle: done - {done.name} still holds your keys; delete it once the bot works here")


def main() -> None:
    args = sys.argv[1:]
    dev, lan, no_browser = "--dev" in args, "--lan" in args, "--no-browser" in args or os.environ.get("NO_BROWSER") == "1"
    wanted = None
    if "--port" in args:
        try:
            wanted = int(args[args.index("--port") + 1])
        except (IndexError, ValueError):
            sys.exit("Use it like this: run.bat --port 8080")

    if "--export" in args:
        export_bundle()
        return

    say("")
    say("PouchWale Order Status Bot - starting on this computer")
    check_python()
    ensure_libraries()
    import_bundle()
    ensure_env()
    ensure_dashboard("--build" in args)
    host = "0.0.0.0" if lan else "127.0.0.1"
    port = pick_port(wanted, host)
    if port != 8000 and not wanted:
        step(f"port: 8000 is taken by another program, using {port}")
    else:
        step(f"port: {port}")
    if lan:
        step("LAN mode: computers on this network can open it (not the internet, not WhatsApp)")

    cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", host, "--port", str(port)]
    if dev:
        cmd += ["--reload", "--reload-dir", "app"]
    proc = subprocess.Popen(cmd, cwd=BACKEND)
    threading.Thread(target=wait_and_open, args=(f"http://127.0.0.1:{port}", proc, not no_browser, port if lan else None), daemon=True).start()
    try:
        code = proc.wait()
    except KeyboardInterrupt:
        say("\nStopping the server ...")
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        code = 0
    if code:
        say(f"\nThe server stopped with an error (code {code}) - the reason is in the lines above.")
    sys.exit(code)


if __name__ == "__main__":
    main()
