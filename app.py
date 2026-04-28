import html as html_mod
import os
import re
import secrets
from collections import Counter
from datetime import date, datetime
from functools import wraps
from pathlib import Path

from flask import (
    Flask, abort, flash, g, jsonify, make_response, redirect, render_template,
    request, session, url_for,
)
from markupsafe import Markup
from werkzeug.security import check_password_hash, generate_password_hash

import db
import itunes
import streaming


SECRET_KEY_FILE = Path(
    os.environ.get("SONGBOX_SECRET_FILE", Path(__file__).parent / ".secret_key")
)


def _load_secret_key():
    env = os.environ.get("FLASK_SECRET_KEY")
    if env:
        return env.encode()
    SECRET_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    if SECRET_KEY_FILE.exists():
        return SECRET_KEY_FILE.read_bytes()
    k = secrets.token_bytes(32)
    SECRET_KEY_FILE.write_bytes(k)
    return k


app = Flask(__name__)
app.secret_key = _load_secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 30,
)


# ---------- auth helpers ----------

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_]{2,19}$")

GUEST_USERNAME = "_guest"
MAX_GUEST_NAME_LEN = 40


def _guest_user_id():
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM users WHERE username = ?", (GUEST_USERNAME,)
        ).fetchone()
    return row["id"] if row else None


def current_user():
    if "_user" in g.__dict__:
        return g._user
    uid = session.get("user_id")
    if not uid:
        g._user = None
        return None
    with db.get_conn() as conn:
        g._user = conn.execute(
            "SELECT id, username, display_name FROM users WHERE id = ?", (uid,)
        ).fetchone()
    return g._user


def login_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not current_user():
            return redirect(url_for("login", next=request.path))
        return f(*args, **kwargs)
    return wrapped


# ---------- filters / globals ----------

@app.template_filter("author_color")
def author_color(name):
    if not name:
        return "hsl(0 0% 25%)"
    n = str(name)
    h = sum(ord(c) * (i + 1) for i, c in enumerate(n)) % 360
    return f"hsl({h} 48% 36%)"


@app.template_filter("initials")
def initials(name):
    if not name:
        return "?"
    words = str(name).strip().split()
    if not words:
        return "?"
    if len(words) >= 2:
        return (words[0][:1] + words[-1][:1]).upper()
    return words[0][:2].upper()


@app.template_filter("stars")
def stars(value):
    if value is None:
        return ""
    full = int(value)
    half = 1 if (value - full) >= 0.5 else 0
    empty = 5 - full - half
    return ("★" * full) + ("½" if half else "") + ("☆" * empty)


# ---------- post rendering: @song + @time tokens ----------

SONG_MENTION = re.compile(r"@song:(\d+)")
TIME_MENTION = re.compile(
    r"@time:(\d+):(\d+(?::\d+)?(?:\.\d+)?)-(\d+(?::\d+)?(?:\.\d+)?)"
)
COMPARE_MENTION = re.compile(r"@compare:(\d+),(\d+)")
COMPOSER_MENTION = re.compile(r"@composer:([A-Za-z][A-Za-z0-9._]*)")
YT_LINK_MENTION = re.compile(r"@yt-link:(\S+)")

YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _parse_yt_t_param(raw):
    """Parse YouTube t= values like '83', '83s', '1m23s', '1h2m3s'."""
    if not raw:
        return 0
    raw = raw.strip()
    if raw.isdigit():
        return int(raw)
    m = re.fullmatch(r"(\d+)s", raw)
    if m:
        return int(m.group(1))
    total = 0
    matched = False
    for num, unit in re.findall(r"(\d+)([hms])", raw):
        matched = True
        n = int(num)
        if unit == "h":
            total += n * 3600
        elif unit == "m":
            total += n * 60
        elif unit == "s":
            total += n
    return total if matched else 0


def _parse_yt_link(token):
    """Return (video_id, start_seconds) or (None, 0) if unparseable."""
    token = html_mod.unescape(token).rstrip(".,!?;:)]\"'")
    if YT_ID_RE.match(token):
        return (token, 0)

    candidate = token
    if "://" not in candidate:
        candidate = "https://" + candidate
    try:
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(candidate)
    except Exception:
        return (None, 0)

    host = parsed.netloc.lower().lstrip("www.")
    video_id = None
    if host == "youtu.be":
        video_id = parsed.path.lstrip("/").split("/")[0]
    elif host in ("youtube.com", "m.youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        if parsed.path.startswith("/embed/"):
            video_id = parsed.path.split("/embed/", 1)[1].split("/", 1)[0]
        elif parsed.path.startswith("/shorts/"):
            video_id = parsed.path.split("/shorts/", 1)[1].split("/", 1)[0]
        elif parsed.path.startswith("/v/"):
            video_id = parsed.path.split("/v/", 1)[1].split("/", 1)[0]
        else:
            video_id = (parse_qs(parsed.query).get("v") or [None])[0]

    if not video_id or not YT_ID_RE.match(video_id):
        return (None, 0)

    t_raw = (parse_qs(parsed.query).get("t") or parse_qs(parsed.query).get("start") or [None])[0]
    return (video_id, _parse_yt_t_param(t_raw))

MOOD_TAGS = [
    "melancholic", "euphoric", "tender", "angry",
    "nostalgic", "transcendent", "hopeful", "anxious",
    "romantic", "calm", "intense", "playful",
]
CONTEXT_TAGS = [
    "gym", "drive", "study", "3am",
    "monsoon", "wedding", "breakup", "party",
    "commute", "cooking", "walk", "workout-cooldown",
]


def _parse_time(token):
    if ":" in token:
        m, _, s = token.partition(":")
        return int(m) * 60 + float(s)
    return float(token)


def _fmt_time(sec):
    sec = float(sec)
    m = int(sec // 60)
    s = int(round(sec - m * 60))
    if s == 60:
        m, s = m + 1, 0
    return f"{m}:{s:02d}"


def _songs_by_id(ids):
    if not ids:
        return {}
    ids = list(ids)
    qmarks = ",".join("?" * len(ids))
    with db.get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, title, artist, artwork_url, preview_url FROM songs WHERE id IN ({qmarks})",
            tuple(ids),
        ).fetchall()
    return {r["id"]: r for r in rows}


def render_post(body):
    """Convert @song, @time, @compare, @composer tokens into safe HTML."""
    if not body:
        return ""
    ids = set()
    for m in SONG_MENTION.finditer(body):
        ids.add(int(m.group(1)))
    for m in TIME_MENTION.finditer(body):
        ids.add(int(m.group(1)))
    for m in COMPARE_MENTION.finditer(body):
        ids.add(int(m.group(1)))
        ids.add(int(m.group(2)))
    songs = _songs_by_id(ids)

    escaped = html_mod.escape(body)

    def replace_song(match):
        sid = int(match.group(1))
        s = songs.get(sid)
        if not s:
            return match.group(0)
        title = html_mod.escape(s["title"])
        artist = html_mod.escape(s["artist"])
        artwork = html_mod.escape(s["artwork_url"] or "")
        preview = html_mod.escape(s["preview_url"] or "")
        return (
            f'<a href="/song/{sid}" class="mention-song" '
            f'data-song-id="{sid}" data-title="{title}" data-artist="{artist}" '
            f'data-artwork="{artwork}" data-preview="{preview}">'
            f'<span class="ms-title">{title}</span>'
            f'<span class="ms-sep"> · </span>'
            f'<span class="ms-artist">{artist}</span>'
            f'</a>'
        )

    def replace_time(match):
        sid = int(match.group(1))
        try:
            start = _parse_time(match.group(2))
            end = _parse_time(match.group(3))
        except ValueError:
            return match.group(0)
        s = songs.get(sid)
        if not s or not s["preview_url"]:
            return match.group(0)
        preview = html_mod.escape(s["preview_url"])
        title = html_mod.escape(s["title"])
        PREVIEW_MAX = 30
        outside = start >= PREVIEW_MAX
        partial = (not outside) and end > PREVIEW_MAX
        extra_class = " preview-fallback" if outside else (" preview-partial" if partial else "")
        tooltip_hint = ""
        if outside:
            tooltip_hint = " · plays 30s preview (requested range outside preview)"
        elif partial:
            tooltip_hint = " · preview only covers 0:00–0:30"
        hint_html = '<span class="pf-hint">preview</span>' if (outside or partial) else ""
        return (
            f'<button type="button" class="mention-time{extra_class}" '
            f'data-preview="{preview}" data-song-id="{sid}" '
            f'data-start="{start}" data-end="{end}" '
            f'title="{title} · {_fmt_time(start)}–{_fmt_time(end)}{tooltip_hint}">'
            f'▶ {_fmt_time(start)}–{_fmt_time(end)}'
            f'{hint_html}'
            f'</button>'
        )

    def replace_compare(match):
        a = int(match.group(1))
        b = int(match.group(2))
        sa, sb = songs.get(a), songs.get(b)
        if not sa or not sb:
            return match.group(0)

        def col(s):
            sid = s["id"]
            title = html_mod.escape(s["title"])
            artist = html_mod.escape(s["artist"])
            artwork = html_mod.escape(s["artwork_url"] or "")
            img_html = f'<img src="{artwork}" alt="">' if artwork else ''
            return (
                f'<a class="mc-col" href="/song/{sid}">'
                f'{img_html}'
                f'<div class="mc-title">{title}</div>'
                f'<div class="mc-artist">{artist}</div>'
                f'</a>'
            )

        return (
            f'<div class="mention-compare">'
            f'{col(sa)}<div class="mc-vs">vs</div>{col(sb)}'
            f'</div>'
        )

    def replace_composer(match):
        name = match.group(1)
        safe = html_mod.escape(name)
        from urllib.parse import quote
        return (
            f'<a class="mention-composer" '
            f'href="/discover?composer={quote(name)}">'
            f'<span class="mc-note">♪</span> {safe}'
            f'</a>'
        )

    def replace_yt_link(match):
        token = match.group(1)
        video_id, start = _parse_yt_link(token)
        if not video_id:
            return match.group(0)
        label = f"▶ YouTube"
        if start > 0:
            label += f" · {_fmt_time(start)}"
        return (
            f'<button type="button" class="mention-yt" '
            f'data-video-id="{html_mod.escape(video_id)}" '
            f'data-start="{start}" '
            f'title="YouTube · opens at {_fmt_time(start)}">'
            f'{label}</button>'
        )

    escaped = COMPARE_MENTION.sub(replace_compare, escaped)
    escaped = YT_LINK_MENTION.sub(replace_yt_link, escaped)
    escaped = SONG_MENTION.sub(replace_song, escaped)
    escaped = TIME_MENTION.sub(replace_time, escaped)
    escaped = COMPOSER_MENTION.sub(replace_composer, escaped)
    escaped = escaped.replace("\n", "<br>")
    return escaped


@app.template_filter("render_post")
def render_post_filter(body):
    return Markup(render_post(body))


@app.route("/api/songs")
def api_songs():
    q = request.args.get("q", "").strip()
    if len(q) < 1:
        return jsonify(results=[])

    like = f"%{q}%"
    prefix = f"{q}%"
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT id, title, artist, artwork_url, itunes_id
               FROM songs
               WHERE title LIKE ? OR artist LIKE ?
               ORDER BY
                   CASE WHEN title LIKE ? THEN 0
                        WHEN artist LIKE ? THEN 1
                        ELSE 2 END,
                   title
               LIMIT 10""",
            (like, like, prefix, prefix),
        ).fetchall()
    results = [{**dict(r), "source": "local"} for r in rows]

    # Top up from iTunes when local results are sparse so autocomplete
    # can reach any iTunes song, not only ones already in the local DB.
    # Only for logged-in users — the import endpoint requires login, so guests
    # picking an iTunes-only result would hit a 401.
    LOCAL_THRESHOLD = 6
    MAX_RESULTS = 10
    if current_user() and len(results) < LOCAL_THRESHOLD:
        try:
            itunes_hits = itunes.search_songs(q, limit=MAX_RESULTS)
            seen = {r["itunes_id"] for r in results}
            for h in itunes_hits:
                if h["itunes_id"] in seen:
                    continue
                results.append({
                    "id": None,
                    "itunes_id": h["itunes_id"],
                    "title": h["title"],
                    "artist": h["artist"],
                    "artwork_url": h["artwork_url"],
                    "source": "itunes",
                })
                if len(results) >= MAX_RESULTS:
                    break
        except Exception:
            pass  # network hiccup shouldn't blank the dropdown

    return jsonify(results=results)


@app.route("/api/songs/import", methods=["POST"])
@login_required
def api_songs_import():
    """Persist an iTunes song into the local catalog and return its local id.
    Used by the @ autocomplete when a user picks an iTunes-only result."""
    itunes_id = request.values.get("itunes_id", "").strip()
    if not itunes_id:
        return jsonify(error="itunes_id required"), 400
    with db.get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM songs WHERE itunes_id = ?", (itunes_id,)
        ).fetchone()
        if existing:
            return jsonify(id=existing["id"])

    meta = itunes.lookup_song(itunes_id)
    if not meta:
        return jsonify(error="song not found on iTunes"), 404
    song_id = db.upsert_song(
        itunes_id=itunes_id,
        title=meta["title"],
        artist=meta["artist"],
        album=meta["album"],
        artwork_url=meta["artwork_url"],
        preview_url=meta["preview_url"],
    )
    return jsonify(id=song_id)


@app.template_filter("reltime")
def reltime(v):
    if v in (None, ""):
        return ""
    try:
        if isinstance(v, (int, float)):
            dt = datetime.utcfromtimestamp(float(v))
        else:
            dt = datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return ""
    s = int((datetime.utcnow() - dt).total_seconds())
    if s < 60: return f"{s}s ago"
    if s < 3600: return f"{s // 60}m ago"
    if s < 86400: return f"{s // 3600}h ago"
    if s < 86400 * 30: return f"{s // 86400}d ago"
    if s < 86400 * 365: return f"{s // (86400 * 30)}mo ago"
    return f"{s // (86400 * 365)}y ago"


@app.context_processor
def inject_globals():
    return {
        "app_name": "Songbox",
        "streaming_links": streaming.build_links,
        "current_user": current_user(),
        "MOOD_TAGS": MOOD_TAGS,
        "CONTEXT_TAGS": CONTEXT_TAGS,
    }


# ---------- auth routes ----------

@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("diary"))

    with db.get_conn() as conn:
        # _guest is a sentinel row, not a real first user
        is_first_user = conn.execute(
            "SELECT COUNT(*) FROM users WHERE username != ?", (GUEST_USERNAME,)
        ).fetchone()[0] == 0

    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        display_name = request.form.get("display_name", "").strip()[:40]
        invite_code = request.form.get("invite_code", "").strip()

        if not USERNAME_RE.match(username):
            flash("Username must be 3-20 chars (lowercase letters, digits, underscores) and can't start with an underscore.")
            return render_template("register.html", is_first_user=is_first_user)
        if len(password) < 8:
            flash("Password must be at least 8 characters.")
            return render_template("register.html", is_first_user=is_first_user)

        with db.get_conn() as conn:
            invite_row = None
            if invite_code:
                invite_row = conn.execute(
                    "SELECT * FROM invites WHERE code = ? AND used_by IS NULL",
                    (invite_code,),
                ).fetchone()
                if not invite_row:
                    flash("Invalid or already used invite code.")
                    return render_template("register.html", is_first_user=is_first_user)

            taken = conn.execute(
                "SELECT 1 FROM users WHERE username = ?", (username,)
            ).fetchone()
            if taken:
                flash("Username taken.")
                return render_template("register.html", is_first_user=is_first_user)

            cur = conn.execute(
                "INSERT INTO users (username, password_hash, display_name) VALUES (?, ?, ?)",
                (username, generate_password_hash(password), display_name or username),
            )
            uid = cur.lastrowid
            if invite_row:
                conn.execute(
                    "UPDATE invites SET used_by = ?, used_at = datetime('now') WHERE code = ?",
                    (uid, invite_code),
                )

        session.clear()
        session["user_id"] = uid
        session.permanent = True
        flash(f"Welcome, {display_name or username}!")
        return redirect(url_for("diary"))

    return render_template("register.html", is_first_user=is_first_user)


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("diary"))
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        password = request.form.get("password", "")
        with db.get_conn() as conn:
            row = conn.execute(
                "SELECT id, password_hash FROM users WHERE username = ?", (username,)
            ).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            session.clear()
            session["user_id"] = row["id"]
            session.permanent = True
            nxt = request.args.get("next") or request.form.get("next") or url_for("diary")
            return redirect(nxt)
        flash("Invalid username or password.")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Logged out.")
    return redirect(url_for("login"))


@app.route("/invites")
@login_required
def invites():
    user = current_user()
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT invites.*, u.username AS used_username
               FROM invites LEFT JOIN users u ON u.id = invites.used_by
               WHERE invites.created_by = ?
               ORDER BY invites.created_at DESC""",
            (user["id"],),
        ).fetchall()
    return render_template("invites.html", invites=rows)


@app.route("/invites/new", methods=["POST"])
@login_required
def invites_new():
    user = current_user()
    code = secrets.token_urlsafe(9)
    with db.get_conn() as conn:
        conn.execute(
            "INSERT INTO invites (code, created_by) VALUES (?, ?)", (code, user["id"])
        )
    flash(f"Invite code created: {code}")
    return redirect(url_for("invites"))


@app.route("/account")
@login_required
def account():
    user = current_user()
    with db.get_conn() as conn:
        stats = conn.execute(
            """SELECT
                 (SELECT COUNT(*) FROM logs WHERE user_id = ?) AS log_count,
                 (SELECT COUNT(*) FROM lists WHERE user_id = ?) AS list_count,
                 (SELECT COUNT(*) FROM discussion_posts WHERE user_id = ?) AS post_count,
                 (SELECT COUNT(*) FROM invites WHERE created_by = ?) AS invite_count""",
            (user["id"], user["id"], user["id"], user["id"]),
        ).fetchone()
    return render_template("account.html", stats=stats)


@app.route("/account/delete", methods=["POST"])
@login_required
def account_delete():
    user = current_user()
    if user["username"] == GUEST_USERNAME:
        abort(403)

    password = request.form.get("password", "")
    mode = request.form.get("mode", "anonymize")

    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user["id"],)
        ).fetchone()
        if not row or not check_password_hash(row["password_hash"], password):
            flash("Password didn't match. Account not deleted.")
            return redirect(url_for("account"))

        if mode == "anonymize":
            guest_id = _guest_user_id()
            conn.execute(
                """UPDATE discussion_posts
                   SET user_id = ?, author_name = '[deleted]'
                   WHERE user_id = ?""",
                (guest_id, user["id"]),
            )
        conn.execute("DELETE FROM users WHERE id = ?", (user["id"],))

    session.clear()
    flash("Your account has been deleted.")
    return redirect(url_for("discover"))


@app.route("/invites/<code>/delete", methods=["POST"])
@login_required
def invites_delete(code):
    user = current_user()
    with db.get_conn() as conn:
        conn.execute(
            "DELETE FROM invites WHERE code = ? AND created_by = ? AND used_by IS NULL",
            (code, user["id"]),
        )
    return redirect(url_for("invites"))


# ---------- diary / log / song ----------

FEATURED_MIN_POSTS = 1


def _featured_songs(limit=20, composer=None):
    sql = """SELECT songs.*,
                    COUNT(discussion_posts.id) AS post_count,
                    MAX(discussion_posts.created_at) AS last_post_at,
                    COUNT(DISTINCT discussion_posts.user_id) AS author_count
             FROM songs
             JOIN discussion_posts ON discussion_posts.song_id = songs.id"""
    params = []
    if composer:
        sql += " WHERE songs.composer LIKE ?"
        params.append(f"%{composer}%")
    sql += """ GROUP BY songs.id
               HAVING post_count >= ?
               ORDER BY post_count DESC, last_post_at DESC
               LIMIT ?"""
    params += [FEATURED_MIN_POSTS, limit]
    with db.get_conn() as conn:
        return conn.execute(sql, tuple(params)).fetchall()


@app.route("/diary")
@login_required
def diary():
    user = current_user()
    with db.get_conn() as conn:
        logs = conn.execute(
            """SELECT logs.*, songs.title, songs.artist, songs.album, songs.artwork_url
               FROM logs JOIN songs ON songs.id = logs.song_id
               WHERE logs.user_id = ?
               ORDER BY logs.listened_on DESC, logs.id DESC
               LIMIT 100""",
            (user["id"],),
        ).fetchall()
    featured = _featured_songs(limit=6)
    return render_template("diary.html", logs=logs, featured=featured)


@app.route("/featured")
def featured():
    """Backwards-compat redirect. Discover now hosts the active-discussions view."""
    args = {k: v for k, v in request.args.items()}
    return redirect(url_for("discover", **args), code=301)


@app.route("/")
@app.route("/discover")
def discover():
    q = request.args.get("q", "").strip()
    composer_q = "" if q else request.args.get("composer", "").strip()
    results = []
    latest = []
    active = []
    error = None

    if q:
        try:
            raw = itunes.search_songs(q, limit=30)
        except Exception as e:
            raw = []
            error = f"iTunes search unavailable: {e}"

        if raw:
            itunes_ids = [r["itunes_id"] for r in raw]
            qmarks = ",".join("?" * len(itunes_ids))
            with db.get_conn() as conn:
                rows = conn.execute(
                    f"""SELECT itunes_id, id AS local_id,
                               (SELECT COUNT(*) FROM discussion_posts dp WHERE dp.song_id = songs.id) AS post_count,
                               (SELECT COUNT(*) FROM logs l WHERE l.song_id = songs.id) AS log_count
                        FROM songs WHERE itunes_id IN ({qmarks})""",
                    tuple(itunes_ids),
                ).fetchall()
            by_itunes = {r["itunes_id"]: r for r in rows}
            for r in raw:
                local = by_itunes.get(r["itunes_id"])
                r["local_id"] = local["local_id"] if local else None
                r["post_count"] = local["post_count"] if local else 0
                r["log_count"] = local["log_count"] if local else 0
            results = raw
    else:
        active = _featured_songs(limit=12, composer=composer_q or None)
        latest_sql = """SELECT s.*,
                               (SELECT COUNT(*) FROM discussion_posts dp WHERE dp.song_id = s.id) AS post_count
                        FROM songs s"""
        latest_params = []
        if composer_q:
            latest_sql += " WHERE s.composer LIKE ?"
            latest_params.append(f"%{composer_q}%")
        latest_sql += " ORDER BY s.id DESC LIMIT 24"
        with db.get_conn() as conn:
            latest = conn.execute(latest_sql, tuple(latest_params)).fetchall()

    return render_template(
        "discover.html",
        q=q, composer_q=composer_q,
        results=results, latest=latest, active=active, error=error,
    )


@app.route("/search")
def search():
    return redirect(url_for("discover", q=request.args.get("q", "")), code=301)


@app.route("/catalog")
def catalog():
    args = {k: v for k, v in request.args.items()}
    return redirect(url_for("discover", **args), code=301)


@app.route("/song/<int:song_id>/meta", methods=["POST"])
@login_required
def song_meta(song_id):
    composer = request.form.get("composer", "").strip()[:200] or None
    raag = request.form.get("raag", "").strip()[:80] or None
    tala = request.form.get("tala", "").strip()[:80] or None
    bpm_raw = request.form.get("bpm", "").strip()
    bpm = None
    if bpm_raw:
        try:
            bpm_int = int(bpm_raw)
            if 30 <= bpm_int <= 300:
                bpm = bpm_int
        except ValueError:
            pass
    with db.get_conn() as conn:
        if not conn.execute("SELECT 1 FROM songs WHERE id = ?", (song_id,)).fetchone():
            abort(404)
        conn.execute(
            "UPDATE songs SET composer = ?, raag = ?, tala = ?, bpm = ? WHERE id = ?",
            (composer, raag, tala, bpm, song_id),
        )
    flash("Song info updated.")
    return redirect(url_for("song_detail", song_id=song_id))


@app.route("/log/new", methods=["GET", "POST"])
@login_required
def log_new():
    user = current_user()
    itunes_id = request.values.get("itunes_id", "").strip()
    if not itunes_id:
        abort(400, "itunes_id is required")

    if request.method == "GET":
        meta = itunes.lookup_song(itunes_id)
        if not meta:
            abort(404, "Song not found on iTunes")
        return render_template("log.html", meta=meta, today=date.today().isoformat())

    title = request.form.get("title", "").strip()
    artist = request.form.get("artist", "").strip()
    album = request.form.get("album", "").strip()
    artwork_url = request.form.get("artwork_url", "").strip()
    preview_url = request.form.get("preview_url", "").strip()

    rating_raw = request.form.get("rating", "").strip()
    rating = float(rating_raw) if rating_raw else None
    review = request.form.get("review", "").strip() or None
    listened_on = request.form.get("listened_on", "").strip() or date.today().isoformat()
    is_relisten = 1 if request.form.get("is_relisten") == "on" else 0
    tags = request.form.get("tags", "").strip() or None

    song_id = db.upsert_song(itunes_id, title, artist, album, artwork_url, preview_url)
    with db.get_conn() as conn:
        conn.execute(
            """INSERT INTO logs (user_id, song_id, rating, review, listened_on, is_relisten, tags)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], song_id, rating, review, listened_on, is_relisten, tags),
        )
    flash("Logged.")
    return redirect(url_for("song_detail", song_id=song_id))


@app.route("/song/<int:song_id>")
def song_detail(song_id):
    user = current_user()
    with db.get_conn() as conn:
        song = conn.execute("SELECT * FROM songs WHERE id = ?", (song_id,)).fetchone()
        if not song:
            abort(404)
        if user:
            logs = conn.execute(
                """SELECT * FROM logs WHERE song_id = ? AND user_id = ?
                   ORDER BY listened_on DESC, id DESC""",
                (song_id, user["id"]),
            ).fetchall()
        else:
            logs = []
        rated = [l["rating"] for l in logs if l["rating"] is not None]
        avg = round(sum(rated) / len(rated), 2) if rated else None

        discussion_rows = conn.execute(
            """SELECT dp.id, dp.song_id, dp.parent_id, dp.user_id, dp.body, dp.created_at,
                      COALESCE(dp.author_name, u.display_name, u.username) AS author_name,
                      u.username AS author_username,
                      CASE WHEN dp.author_name IS NOT NULL THEN 1 ELSE 0 END AS is_guest
               FROM discussion_posts dp
               JOIN users u ON u.id = dp.user_id
               WHERE dp.song_id = ?
               ORDER BY dp.created_at ASC""",
            (song_id,),
        ).fetchall()

    thread = _build_thread(discussion_rows)
    return render_template(
        "song.html",
        song=song, logs=logs, avg=avg, total=len(logs),
        thread=thread, total_posts=len(discussion_rows),
    )


@app.route("/log/<int:log_id>/delete", methods=["POST"])
@login_required
def log_delete(log_id):
    user = current_user()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT song_id, user_id FROM logs WHERE id = ?", (log_id,)
        ).fetchone()
        if not row:
            abort(404)
        if row["user_id"] != user["id"]:
            abort(403)
        conn.execute("DELETE FROM logs WHERE id = ?", (log_id,))
    flash("Log deleted.")
    return redirect(url_for("song_detail", song_id=row["song_id"]))


# ---------- lists ----------

@app.route("/lists")
@login_required
def lists_index():
    user = current_user()
    with db.get_conn() as conn:
        rows = conn.execute(
            """SELECT lists.*, COUNT(list_items.song_id) AS item_count
               FROM lists LEFT JOIN list_items ON list_items.list_id = lists.id
               WHERE lists.user_id = ?
               GROUP BY lists.id ORDER BY lists.created_at DESC""",
            (user["id"],),
        ).fetchall()
    return render_template("lists.html", lists=rows)


@app.route("/lists/new", methods=["POST"])
@login_required
def list_create():
    user = current_user()
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip() or None
    if not name:
        flash("List name required.")
        return redirect(url_for("lists_index"))
    with db.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO lists (user_id, name, description) VALUES (?, ?, ?)",
            (user["id"], name, description),
        )
        list_id = cur.lastrowid
    return redirect(url_for("list_detail", list_id=list_id))


def _owned_list(conn, list_id, user_id):
    lst = conn.execute("SELECT * FROM lists WHERE id = ?", (list_id,)).fetchone()
    if not lst:
        abort(404)
    if lst["user_id"] != user_id:
        abort(403)
    return lst


@app.route("/lists/<int:list_id>")
@login_required
def list_detail(list_id):
    user = current_user()
    with db.get_conn() as conn:
        lst = _owned_list(conn, list_id, user["id"])
        items = conn.execute(
            """SELECT songs.*, list_items.position, list_items.note
               FROM list_items JOIN songs ON songs.id = list_items.song_id
               WHERE list_items.list_id = ?
               ORDER BY list_items.position ASC, list_items.song_id ASC""",
            (list_id,),
        ).fetchall()
    return render_template("list_detail.html", list=lst, items=items)


@app.route("/lists/<int:list_id>/add", methods=["POST"])
@login_required
def list_add(list_id):
    user = current_user()
    song_id = int(request.form.get("song_id", 0))
    note = request.form.get("note", "").strip() or None
    with db.get_conn() as conn:
        _owned_list(conn, list_id, user["id"])
        pos = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM list_items WHERE list_id = ?",
            (list_id,),
        ).fetchone()[0]
        try:
            conn.execute(
                "INSERT INTO list_items (list_id, song_id, position, note) VALUES (?, ?, ?, ?)",
                (list_id, song_id, pos, note),
            )
        except Exception:
            flash("Already in list.")
    return redirect(url_for("list_detail", list_id=list_id))


@app.route("/lists/<int:list_id>/remove/<int:song_id>", methods=["POST"])
@login_required
def list_remove(list_id, song_id):
    user = current_user()
    with db.get_conn() as conn:
        _owned_list(conn, list_id, user["id"])
        conn.execute(
            "DELETE FROM list_items WHERE list_id = ? AND song_id = ?",
            (list_id, song_id),
        )
    return redirect(url_for("list_detail", list_id=list_id))


@app.route("/lists/<int:list_id>/delete", methods=["POST"])
@login_required
def list_delete(list_id):
    user = current_user()
    with db.get_conn() as conn:
        _owned_list(conn, list_id, user["id"])
        conn.execute("DELETE FROM lists WHERE id = ?", (list_id,))
    return redirect(url_for("lists_index"))


# ---------- stats ----------

@app.route("/stats")
@login_required
def stats():
    user = current_user()
    with db.get_conn() as conn:
        total_logs = conn.execute(
            "SELECT COUNT(*) FROM logs WHERE user_id = ?", (user["id"],)
        ).fetchone()[0]
        unique_songs = conn.execute(
            "SELECT COUNT(DISTINCT song_id) FROM logs WHERE user_id = ?", (user["id"],)
        ).fetchone()[0]
        rated = conn.execute(
            "SELECT rating FROM logs WHERE user_id = ? AND rating IS NOT NULL",
            (user["id"],),
        ).fetchall()
        ratings = [r["rating"] for r in rated]
        avg = round(sum(ratings) / len(ratings), 2) if ratings else None

        artist_rows = conn.execute(
            """SELECT songs.artist, COUNT(*) AS n
               FROM logs JOIN songs ON songs.id = logs.song_id
               WHERE logs.user_id = ?
               GROUP BY songs.artist ORDER BY n DESC LIMIT 10""",
            (user["id"],),
        ).fetchall()

        relisten_count = conn.execute(
            "SELECT COUNT(*) FROM logs WHERE user_id = ? AND is_relisten = 1",
            (user["id"],),
        ).fetchone()[0]

        tag_rows = conn.execute(
            "SELECT tags FROM logs WHERE user_id = ? AND tags IS NOT NULL AND tags != ''",
            (user["id"],),
        ).fetchall()

    tag_counter = Counter()
    for r in tag_rows:
        for t in (r["tags"] or "").split(","):
            t = t.strip().lower()
            if t:
                tag_counter[t] += 1
    top_tags = tag_counter.most_common(15)

    rating_buckets = Counter()
    for r in ratings:
        rating_buckets[r] = rating_buckets.get(r, 0) + 1
    rating_dist = sorted(rating_buckets.items())

    return render_template(
        "stats.html",
        total_logs=total_logs,
        unique_songs=unique_songs,
        avg=avg,
        artist_rows=artist_rows,
        relisten_count=relisten_count,
        first_listen_count=total_logs - relisten_count,
        top_tags=top_tags,
        rating_dist=rating_dist,
    )


# ---------- discussions ----------

def _build_thread(posts):
    by_id = {p["id"]: {**dict(p), "children": []} for p in posts}
    roots = []
    for p in by_id.values():
        if p["parent_id"] and p["parent_id"] in by_id:
            by_id[p["parent_id"]]["children"].append(p)
        else:
            roots.append(p)

    def sort_rec(nodes):
        nodes.sort(key=lambda n: n["created_at"])
        for n in nodes:
            sort_rec(n["children"])

    sort_rec(roots)
    return roots


@app.route("/song/<int:song_id>/discuss", methods=["GET", "POST"])
def song_discuss(song_id):
    """GET redirects to the combined song page (#discussion).
    POST creates a top-level post. Logged-in users post as themselves;
    anonymous visitors must provide a guest_name."""
    if request.method == "GET":
        return redirect(url_for("song_detail", song_id=song_id) + "#discussion", code=301)

    user = current_user()
    back = url_for("song_detail", song_id=song_id) + "#discussion"
    with db.get_conn() as conn:
        if not conn.execute("SELECT 1 FROM songs WHERE id = ?", (song_id,)).fetchone():
            abort(404)
        body = request.form.get("body", "").strip()
        if not body:
            flash("Empty post.")
            return redirect(back)

        if user:
            poster_uid = user["id"]
            guest_name = None
        else:
            guest_name = request.form.get("guest_name", "").strip()[:MAX_GUEST_NAME_LEN]
            if not guest_name:
                flash("Enter a display name to post as guest.")
                return redirect(back)
            poster_uid = _guest_user_id()

        conn.execute(
            """INSERT INTO discussion_posts (song_id, parent_id, user_id, body, author_name)
               VALUES (?, NULL, ?, ?, ?)""",
            (song_id, poster_uid, body, guest_name),
        )

    resp = make_response(redirect(back))
    if not user and guest_name:
        resp.set_cookie("guest_name", guest_name, max_age=60 * 60 * 24 * 90, samesite="Lax")
    return resp


@app.route("/discuss/<int:post_id>/reply", methods=["POST"])
def discuss_reply(post_id):
    user = current_user()
    body = request.form.get("body", "").strip()
    with db.get_conn() as conn:
        parent = conn.execute(
            "SELECT song_id FROM discussion_posts WHERE id = ?", (post_id,)
        ).fetchone()
        if not parent:
            abort(404)
        song_id = parent["song_id"]
        back = url_for("song_detail", song_id=song_id) + f"#post-{post_id}"
        if not body:
            flash("Empty reply.")
            return redirect(back)

        if user:
            poster_uid = user["id"]
            guest_name = None
        else:
            guest_name = request.form.get("guest_name", "").strip()[:MAX_GUEST_NAME_LEN]
            if not guest_name:
                flash("Enter a display name to reply as guest.")
                return redirect(back)
            poster_uid = _guest_user_id()

        conn.execute(
            """INSERT INTO discussion_posts (song_id, parent_id, user_id, body, author_name)
               VALUES (?, ?, ?, ?, ?)""",
            (song_id, post_id, poster_uid, body, guest_name),
        )

    resp = make_response(redirect(back))
    if not user and guest_name:
        resp.set_cookie("guest_name", guest_name, max_age=60 * 60 * 24 * 90, samesite="Lax")
    return resp


@app.route("/discuss/<int:post_id>/delete", methods=["POST"])
@login_required
def discuss_delete(post_id):
    user = current_user()
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT song_id, user_id FROM discussion_posts WHERE id = ?", (post_id,)
        ).fetchone()
        if not row:
            abort(404)
        if row["user_id"] != user["id"]:
            abort(403)
        conn.execute("DELETE FROM discussion_posts WHERE id = ?", (post_id,))
    return redirect(url_for("song_detail", song_id=row["song_id"]) + "#discussion")


# ---------- error handlers ----------

@app.errorhandler(403)
def forbidden(e):
    return render_template("404.html", message="not yours to access"), 403


@app.errorhandler(404)
def not_found(e):
    return render_template("404.html", message=getattr(e, "description", None)), 404


# ---------- entrypoint ----------

def _find_port():
    import socket
    env_port = os.environ.get("PORT")
    candidates = []
    if env_port:
        candidates.append(int(env_port))
    candidates += [5001, 5002, 5050, 8000, 8080, 3000, 7070, 9090, 4000]
    for p in candidates:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", p))
            s.close()
            return p
        except OSError:
            s.close()
            continue
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


if __name__ == "__main__":
    db.init_db()
    port = _find_port()
    host = os.environ.get("HOST", "127.0.0.1")
    print(f"\n  Songbox running at http://{host}:{port}\n")
    app.run(debug=True, host=host, port=port, use_reloader=False)
