# Songbox — Letterboxd for Songs

A local, web-first song-logging diary. Rate, review, tag, and list songs.
Song-first (not album-first). Built as a local-only Flask app with SQLite.

## Accounts & invites
- **Anyone can register** — open sign-up.
- **Invite codes are optional** — a friend can share one they generated as a personal touch, and it gets consumed on sign-up. But nobody is gated behind an invite.
- Log in, click **Invite** in the top-right, click **Generate new invite code**, send the code + register URL to a friend.
- You can revoke unused codes from the same page. Used codes stay as audit history.
- Visitors can **read and post in discussions without signing up** (guest mode — they provide a display name per post). Personal features (diary, lists, stats, delete-own-post, song-metadata edits) require an account.
- Logs, lists, stats, and diary are **per-user**. Discussions and the songs catalog are **shared**.

## Features (MVP)
- **Search** songs via the iTunes Search API (no API key needed).
- **Log** a song with optional rating (0.5–5 stars), review, listen date, tags, and a **first-listen vs relisten** toggle.
- **Diary** — chronological feed of everything you've logged.
- **Song pages** — aggregate of your logs for a song, with your average rating.
- **Lists** — create themed collections (e.g. "songs that sound like summer 2019").
- **Catalog** — browse a pre-seeded local library (see seeding below) with filter + pagination; click Log on any song.
- **Stats** — total logs, top artists, rating distribution, top mood tags, first-listen vs relisten counts.
- **30-second previews** play inline where iTunes provides them.

## Run

```bash
python -m pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5001

(To use a different port: `set PORT=5050 && python app.py` on Windows cmd, or `$env:PORT=5050; python app.py` in PowerShell.)

The SQLite database is created automatically at `songdiary.db` in the project folder.

### Seed the catalog with Tamil songs (optional)

```bash
python seed_tamil.py
```

This fans out ~115 queries to the iTunes Search API (India store) across major
Tamil composers, playback singers, soundtracks, and keywords, then dedupes and
inserts into your local `songs` table. Takes ~30s and yields ~12,000 tracks.
iTunes caps each query at 200, so this isn't "every Tamil song ever recorded" —
but it's a broad, browsable corpus to log against.

After seeding, visit `/catalog` to browse.

## Project layout
```
app.py              # Flask routes
db.py               # SQLite schema + helpers
itunes.py           # iTunes Search API wrapper (stdlib urllib)
requirements.txt
songdiary.db        # created on first run
static/style.css
templates/
  base.html
  diary.html
  search.html
  log.html
  song.html
  lists.html
  list_detail.html
  stats.html
```

## Data model
- `songs` — one row per unique iTunes track logged at least once.
- `logs` — each listening event; many logs per song allowed.
- `lists` + `list_items` — themed collections of songs.

## Design choices (and what makes this not-a-clone)
- **Song-first**, not album-first (Musotic/Musicboard/RYM are all album-weighted).
- **Optional rating** — you can write a review without giving a star (Musicboard forces one).
- **First listen vs relisten** is a first-class field on every log (nobody else models this).
- **Local-first** — no accounts, no cloud. Your diary is a SQLite file you own.
- Web-first UI — one strategic gap vs Musotic (which is mobile-only).

## Letting friends actually reach it
Binding to `127.0.0.1` keeps Songbox local-only. To let invited friends reach it:

- **LAN only:** set `HOST=0.0.0.0` and share `http://<your-local-ip>:<port>` — works on the same Wi-Fi.
  ```bash
  $env:HOST="0.0.0.0"; python app.py
  ```
- **Public URL via tunnel:** install [ngrok](https://ngrok.com/) or [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/), run `ngrok http <port>`, and share the generated URL.
- **Real deploy:** push to Render / Fly.io / Railway / a small VPS. You'll also want to set `FLASK_SECRET_KEY` to a long random string (rather than letting the app generate one in `.secret_key`), put Songbox behind HTTPS, and consider enabling CSRF (Flask-WTF) before exposing to the public internet.

## Future ideas
- Spotify / Apple Music scrobble import (passive listens → one-tap log).
- Lyric-quote cards (shareable images).
- Public/private toggles per log.
- Year-in-review export.
- Multi-user + auth (if you ever want to deploy).
