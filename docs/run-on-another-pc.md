# Run the bot on another PC, or open it from other computers

## A. Move it to another PC (with all your data)

**On the PC where it runs now**
1. Double-click **`export_for_new_pc.bat`**. It makes `transfer-bundle-<date>.zip` in the project folder
   with `backend\.env`, the database (a safe copy, even while the bot runs) and `backend\.secret_key`.
2. Copy that zip to a **USB stick or a private drive**. It holds your passwords and keys: never email it,
   never upload it to GitHub (the project's `.gitignore` already refuses it).

**On the other PC**
1. Get the code: github.com/mihir2452005/Whatsapp-Automation -> **Code -> Download ZIP** and unzip it
   (or `git clone` it). A private repository asks you to sign in to GitHub first.
2. Put the `transfer-bundle-….zip` into that project folder (next to `run.bat`).
3. Double-click **`run.bat`**. The first run:
   * installs Python 3.12 with Windows' installer if it is missing (it asks first),
   * builds the Python environment and installs the libraries (a few minutes, needs internet),
   * asks "Import it now?" for the bundle -> press Enter,
   * starts the bot and opens the dashboard.
4. Delete the `….zip.imported` file once the bot works there.

Without a bundle the other PC starts with sample data and WhatsApp simulated - fine for trying it out.

**Run it on only one PC at a time with real WhatsApp.** Two copies with the same WATI token would both
answer customers and both import data.

## B. Open it from other computers / phones on the same network

Double-click **`run_lan.bat`** on the PC that runs the bot.
* The first time, it asks to add a Windows Firewall rule; Windows then asks for administrator approval.
  The rule lets in **only computers on your local network**, **only on ports 8000-8010**.
* The window then shows the address for the others, e.g. `http://10.192.193.14:8000/admin/`.
* Everyone signs in with their own account (create the owner first).
* To remove the firewall rule later:
  `netsh advfirewall firewall delete rule name="PouchWale Order Bot (LAN)"`

What this is **not**: an IP like 10.x / 192.168.x is a private office address. The internet cannot reach
it, so WhatsApp customers and WATI cannot either - WATI needs a public `https://` address. For real
customers use the Render deployment (see `docs/v2-go-live.md`).

## Options for run.bat

| Command | What it does |
|---|---|
| `run.bat` | start on this PC only, open the browser |
| `run_lan.bat` | start for the whole local network |
| `run.bat --export` | same as `export_for_new_pc.bat` |
| `run.bat --port 8080` | use a specific port |
| `run.bat --dev` | restart automatically when code changes |
| `run.bat --build` | rebuild the dashboard first (needs Node.js) |
