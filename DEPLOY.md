# Deploying Songbox to PythonAnywhere (free tier)

End state: `https://<username>.pythonanywhere.com` — a live, HTTPS URL you can send to friends. Time estimate: **~15 minutes** first time.

---

## 1. Create a free PythonAnywhere account
- Go to <https://www.pythonanywhere.com/registration/register/beginner/>
- Pick a username — it becomes your subdomain (e.g. `kaviya.pythonanywhere.com`)
- Verify email and log in.

## 2. Upload the project
There's a zip ready for you: `songbox-deploy.zip` (~1.5 MB) in the project folder.

1. On PythonAnywhere, top nav → **Files**.
2. You'll see a home directory at `/home/<username>/`.
3. Click **Upload a file** → select `songbox-deploy.zip`.
4. Top nav → **Consoles** → **Bash** (starts a new shell).
5. Unzip and rename the folder to `songbox`:
   ```bash
   cd ~
   unzip songbox-deploy.zip -d songbox
   cd songbox
   ls       # you should see app.py, db.py, wsgi.py, templates/, static/, songdiary.db, etc.
   ```

## 3. Install dependencies
Still in that Bash console:
```bash
pip3.10 install --user -r requirements.txt
```
(PythonAnywhere supports multiple Python versions — 3.10 is reliable on the free tier. If `pip3.10` fails, try `pip3.11`.)

## 4. Create the web app
1. Top nav → **Web** → **Add a new web app**.
2. Domain: accept the default `<username>.pythonanywhere.com` → **Next**.
3. Framework: **Manual configuration** (not the Flask template — we have our own WSGI file) → **Next**.
4. Python version: pick **3.10** (match whatever you used for `pip3.10` above) → **Next**.
5. Click through to finish — it creates a placeholder web app.

## 5. Wire up the WSGI file
On the Web tab, scroll to **Code** → click the link next to "WSGI configuration file" (it opens an editor for `/var/www/<username>_pythonanywhere_com_wsgi.py`).

Replace the entire contents with:

```python
import os
import sys

project = "/home/<username>/songbox"  # <-- replace <username>
if project not in sys.path:
    sys.path.insert(0, project)

os.environ.setdefault("SONGBOX_DB", f"{project}/songdiary.db")
os.environ.setdefault("SONGBOX_SECRET_FILE", f"{project}/.secret_key")
# Optional: set a long random string here so sessions survive redeploys.
# os.environ.setdefault("FLASK_SECRET_KEY", "paste-a-long-random-string-here")

from wsgi import application
```

Save.

## 6. Set the source directory
Still on the Web tab, scroll to **Code**:
- **Source code:** `/home/<username>/songbox`
- **Working directory:** `/home/<username>/songbox`

## 7. Reload the app
Top of the Web tab → big green **Reload** button.

Wait ~5 seconds, then visit `https://<username>.pythonanywhere.com` — you should see Songbox's login/register page.

## 8. Create your account (you are the first user)
- Click **Register**.
- The form won't ask for an invite code (first user gets a free pass).
- Pick a username + password (≥ 8 chars) → you're in.

## 9. Invite friends
- Top-right → **Invite** → **Generate new invite code**.
- Send them the code + this URL: `https://<username>.pythonanywhere.com/register`.
- They paste the code on the register page and sign up.

---

## Things to know on the free tier

### Outbound network whitelist
PythonAnywhere's free tier blocks most outbound HTTPS calls. The effect on Songbox:

| Feature | Affected? |
|---|---|
| Browsing **Catalog** (uses local DB) | ✅ works |
| **Discussions**, logs, lists, stats | ✅ works — all local |
| Showing **artwork and previews** | ✅ works — images load in the user's browser directly from Apple's CDN, not via your server |
| **Search** (hits iTunes API) | ⚠️ likely broken on free tier. `itunes.apple.com` may or may not be on the whitelist. |
| **Seeding new songs** via `seed_tamil.py` | ⚠️ same issue — but you don't need to reseed; `songdiary.db` ships with 12,270 Tamil songs already. |

If Search is blocked, your users can still:
- Browse the pre-seeded Catalog
- Log, review, discuss, list, stat any of those 12K songs
- Paid ($5/mo) PythonAnywhere plans lift the whitelist entirely.

You can also request `itunes.apple.com` be added to the free-tier whitelist: <https://www.pythonanywhere.com/whitelist/>.

### Inactivity sleep
Free apps don't sleep per-request (unlike Render/Fly). They only get disabled if the account sits unused for ~3 months. Cold starts aren't a concern.

### CPU seconds
Free tier gives you 100 CPU-seconds/day. Plenty for a friends-scale Songbox. You'll see a bar on the dashboard.

### Custom domain
Not free. You're stuck on `<username>.pythonanywhere.com` unless you upgrade.

---

## Pushing code updates later
When you change code locally:

1. Re-zip (exclude `.secret_key` and `songdiary.db` so you don't clobber prod data):
   ```powershell
   # PowerShell, from the project folder
   Compress-Archive -Path app.py,db.py,itunes.py,streaming.py,seed_tamil.py,wsgi.py,requirements.txt,templates,static -DestinationPath songbox-update.zip -Force
   ```
2. Upload `songbox-update.zip` via **Files**.
3. In a Bash console:
   ```bash
   cd ~/songbox
   unzip -o ~/songbox-update.zip
   ```
4. Web tab → **Reload**.

---

## If something's wrong
- **500 error / app doesn't load:** Web tab → scroll to **Log files** → click **Error log**. Last lines tell you what broke. Typical issue: wrong Python version or pip installed packages into the wrong `python3.X --user` path.
- **ImportError for Flask:** you ran `pip3.11 install` but the Web tab is set to Python 3.10 (or vice versa). Match them up and reload.
- **Database locked errors:** free tier hits concurrency limits at ~2 web workers; usually fine for a friends-only app.
