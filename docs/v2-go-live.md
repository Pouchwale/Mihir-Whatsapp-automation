# Version 2.0.0: what changed, and how to switch it on

Read this before pushing v2 to GitHub. **A push to `main` starts a Render deploy at once.**

## What v2 adds

| Area | What it does | Where |
|---|---|---|
| Accounts | Owners and admins sign in with WhatsApp number + password + a one-time code. Employees sign in with user ID + password and see only their inbox. Wrong attempts lock the account. | Security -> People |
| Employee inbox | Chats a workflow hands to a person are answered from this site, passed between employees, and handed back to the bot. | Conversations -> Employee inbox |
| Activity log | Every action: who, when, IP, what changed (passwords masked). Tamper-evident; export JSON / CSV. | Security -> Activity log |
| Alert emails | Any number of addresses, each choosing its alert types. | Security -> System -> Alert emails |
| Auto-recovery | A failed order / customer import is emailed **at the first failure**, retried after 1, 3 and 5 minutes, emailed again if still failing, and when it recovers. Customers keep the last good data meanwhile. | System -> Auto-recovery |
| WhatsApp status | Live badge on every page (updated by every message sent and received, plus a light check each minute when idle), history, email when WATI goes down / comes back. | Top bar, System -> WhatsApp status |
| Bot Live / Offline | Offline = nobody but test numbers gets a reply, by any path. Changing it needs password + code, is logged and emailed. | Top bar |
| Backups | The whole database every day + every changed import file, to Google Drive, kept 60 days, restore from the dashboard (password + code). | System -> Backups |
| Approvals | Password + one-time code for: bot Live/Offline, restore, removing a person, adding/changing admins, deleting a workflow, resetting saved settings. | automatic |
| Security | Security headers, real client IPs behind Render, start/stop emails, the `/admin` file-read hole closed. | - |

## Before you push (in this order)

1. **Render plan.** The free web service sleeps when idle, so scheduled imports, retries, WATI checks and
   the daily backup do not run while it sleeps; free Postgres expires. Move the service to at least
   **Starter** and the database to a **paid** plan.
2. **Render account security.** Render -> Account settings -> turn on **two-factor authentication** for
   everyone; Workspace -> Members: keep only people who deploy. The app cannot lock Render's own
   "suspend / delete service" buttons; this is how you protect them.
3. **Email (so codes and alerts can be sent).** Create a free Brevo (or Resend) account, verify the
   `pouchwale.com` sender, create an API key. On Render -> the service -> Environment add:
   `MAIL_PROVIDER=brevo`, `MAIL_FROM=alerts@pouchwale.com`, `MAIL_API_KEY=<key>`.
   *Do this before the deploy*: once the owner exists, an admin whose session ends needs a code.
4. **Push** (only when you decide). Render deploys v2.

## Right after the deploy

1. Open the dashboard. It shows **Create the owner**: enter the `ADMIN_KEY` from Render once, your name,
   user ID, WhatsApp number, email and a password. From then on the admin key opens nothing.
2. **System -> Alert emails**: press *Send test*, then add each address and tick what it should get
   (at least one address each for data failures, WhatsApp status, security and backups).
3. **System -> Backups**: follow *How to set this up* (Google Cloud service account + a **Shared Drive**
   folder), Save, *Test*, *Back up now*.
4. **WhatsApp code template** (optional but recommended): WhatsApp templates -> new, category
   **AUTHENTICATION**, name e.g. `admin_login_code`, body `{{1}} is your verification code.` Once Meta
   approves it, enter the name under System -> Sign-in & security. Until then codes go by email.
5. **System -> Sign-in & security -> Test mode**: enter your own phone numbers as test numbers.
6. **Security -> People**: add the other admins and the employees (they set their own password at first
   sign-in).
7. **Go live** page: everything should be green, including the new *Accounts, alerts and backups* group.

The bot stays **Live** after the deploy, exactly as before. Taking it Offline is a deliberate action.

## Releases

The running version is in the dashboard footer, System -> Version and `/health`. For each release:
bump `VERSION` and add a `CHANGES` entry in `backend/app/version.py`, commit, `git tag vX.Y.Z`, push.
