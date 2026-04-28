"""
Seed the local songs table with a broad corpus of Tamil songs from the iTunes
Search API (India store). Run once:

    python seed_tamil.py

The iTunes Search API has no single "all Tamil songs" endpoint and caps each
query at 200 results. This script fans out across many Tamil composers,
playback singers, and soundtrack keywords, dedupes by track id, and inserts
into the local songs table. Expect ~1,500-3,000 unique tracks depending on
what the API returns today.
"""

import json
import time
import urllib.parse
import urllib.request

import db

SEARCH_URL = "https://itunes.apple.com/search"

COMPOSERS = [
    "A R Rahman", "Ilaiyaraaja", "Anirudh Ravichander", "Yuvan Shankar Raja",
    "Harris Jayaraj", "G V Prakash", "Hiphop Tamizha", "Santhosh Narayanan",
    "Devi Sri Prasad", "Thaman S", "D Imman", "Vidyasagar", "Deva",
    "M S Viswanathan", "K V Mahadevan", "Shankar Ganesh", "Sam C S",
    "Sean Roldan", "Govind Vasantha", "Ghibran", "Darbuka Siva",
    "Leon James", "Pradeep Kumar",
]

SINGERS = [
    "Sid Sriram", "S P Balasubrahmanyam", "Hariharan", "P Unnikrishnan",
    "Shankar Mahadevan tamil", "K S Chithra tamil", "Bombay Jayashri",
    "Shreya Ghoshal tamil", "Vijay Yesudas tamil", "Dhanush singer",
    "Karthik singer tamil", "Chinmayi", "Anirudh singer", "Andrea Jeremiah",
    "Haricharan", "Saindhavi", "Sunidhi Chauhan tamil", "Shakthisree Gopalan",
    "Yogi Sekar", "Benny Dayal", "Naresh Iyer", "Aalap Raju",
    "Sathyaprakash", "Pradeep Kumar singer", "Sadhana Sargam tamil",
]

SOUNDTRACKS = [
    "Leo tamil", "Vikram tamil", "Jailer tamil", "Master tamil",
    "Kaithi tamil", "96 tamil", "Kaaka Muttai", "Asuran tamil",
    "Karnan tamil", "Soorarai Pottru", "Vada Chennai", "Pariyerum Perumal",
    "Mersal tamil", "Sarkar tamil", "Bigil tamil", "Beast tamil",
    "Varisu tamil", "Thunivu tamil", "Ponniyin Selvan", "Viduthalai",
    "Maamannan", "Jigarthanda DoubleX", "Captain Miller",
    "Aayirathil Oruvan", "Kaaviya Thalaivan", "OK Kanmani",
    "Raavanan tamil", "Roja tamil", "Bombay tamil", "Minsara Kanavu",
    "Kannathil Muthamittal", "Anbe Sivam", "Nayakan",
    "Thiruda Thiruda", "Iruvar tamil", "Dil Se tamil",
    "Vinnaithaandi Varuvaayaa", "Ye Maaya Chesave tamil",
    "Aashiq Banaya Aapne tamil", "Kadhalan", "Gentleman tamil",
    "Kadhal Desam", "Duet tamil", "Mouna Ragam",
]

KEYWORDS = [
    "tamil hits", "kollywood", "tamil songs", "tamil melody",
    "tamil folk", "tamil love songs", "tamil devotional",
    "thalapathy vijay songs", "rajinikanth songs", "ajith songs",
    "kamal haasan songs", "suriya songs", "dhanush songs",
    "vijay sethupathi songs", "sivakarthikeyan songs",
    "tamil rap", "tamil indie", "tamil classical", "carnatic tamil",
    "tamil 90s", "tamil 2000s", "tamil 2010s", "tamil 2020s",
]

ALL_TERMS = COMPOSERS + SINGERS + SOUNDTRACKS + KEYWORDS


def fetch(term, limit=200):
    params = {
        "term": term,
        "media": "music",
        "entity": "song",
        "limit": limit,
        "country": "in",
    }
    url = f"{SEARCH_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "SongDiary-Seed/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8")).get("results", [])
    except Exception as e:
        print(f"  ! {term}: {e}")
        return []


def likely_tamil(track, term):
    genre = (track.get("primaryGenreName") or "").lower()
    if "tamil" in genre:
        return True
    if genre in {"indian", "world", "soundtrack"}:
        return True
    artist = (track.get("artistName") or "").lower()
    for name in COMPOSERS + SINGERS:
        if name.lower().split()[0] in artist:
            return True
    if "tamil" in term.lower() or term in SOUNDTRACKS:
        return True
    return False


def main():
    db.init_db()
    seen = set()
    inserted = 0
    skipped_dupe = 0
    skipped_filter = 0

    for i, term in enumerate(ALL_TERMS, 1):
        print(f"[{i}/{len(ALL_TERMS)}] {term}...", end=" ")
        results = fetch(term)
        kept = 0
        for r in results:
            tid = r.get("trackId")
            if not tid or not r.get("trackName"):
                continue
            key = str(tid)
            if key in seen:
                skipped_dupe += 1
                continue
            if not likely_tamil(r, term):
                skipped_filter += 1
                continue
            seen.add(key)
            artwork = (r.get("artworkUrl100") or "").replace("100x100", "300x300")
            db.upsert_song(
                itunes_id=key,
                title=r.get("trackName", ""),
                artist=r.get("artistName", ""),
                album=r.get("collectionName", ""),
                artwork_url=artwork,
                preview_url=r.get("previewUrl", ""),
            )
            inserted += 1
            kept += 1
        print(f"got {len(results)}, kept {kept}")
        time.sleep(0.15)

    with db.get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM songs").fetchone()[0]

    print()
    print(f"Inserted this run: {inserted}")
    print(f"Skipped (duplicate across queries): {skipped_dupe}")
    print(f"Skipped (not likely Tamil): {skipped_filter}")
    print(f"Total songs now in DB: {total}")


if __name__ == "__main__":
    main()
