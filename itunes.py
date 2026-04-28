import json
import urllib.parse
import urllib.request

SEARCH_URL = "https://itunes.apple.com/search"


def search_songs(query, limit=20):
    if not query.strip():
        return []
    params = {
        "term": query,
        "media": "music",
        "entity": "song",
        "limit": limit,
    }
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "SongDiary/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [
        {
            "itunes_id": str(r["trackId"]),
            "title": r.get("trackName", ""),
            "artist": r.get("artistName", ""),
            "album": r.get("collectionName", ""),
            "artwork_url": (r.get("artworkUrl100") or "").replace("100x100", "300x300"),
            "preview_url": r.get("previewUrl", ""),
        }
        for r in data.get("results", [])
        if r.get("trackId") and r.get("trackName")
    ]


def lookup_song(itunes_id):
    url = f"https://itunes.apple.com/lookup?id={urllib.parse.quote(str(itunes_id))}"
    req = urllib.request.Request(url, headers={"User-Agent": "SongDiary/1.0"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    for r in data.get("results", []):
        if r.get("wrapperType") == "track":
            return {
                "itunes_id": str(r["trackId"]),
                "title": r.get("trackName", ""),
                "artist": r.get("artistName", ""),
                "album": r.get("collectionName", ""),
                "artwork_url": (r.get("artworkUrl100") or "").replace("100x100", "300x300"),
                "preview_url": r.get("previewUrl", ""),
            }
    return None
