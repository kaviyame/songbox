"""
Build "listen on <platform>" links for a song.

Apple Music gets a direct link (via iTunes track id) and Song.link gets a
universal aggregator page. Everything else is a search URL — reliable, zero
API cost, opens the platform's native search on click.
"""

import urllib.parse


def build_links(title, artist, itunes_id=None):
    q = f"{title} {artist}".strip()
    q_enc = urllib.parse.quote_plus(q)
    q_path = urllib.parse.quote(q)

    links = []
    if itunes_id:
        links.append(("Song.link", f"https://song.link/i/{itunes_id}"))
        links.append(("Apple Music", f"https://music.apple.com/song/{itunes_id}"))
    links.append(("Spotify", f"https://open.spotify.com/search/{q_enc}"))
    links.append(("YouTube Music", f"https://music.youtube.com/search?q={q_enc}"))
    links.append(("YouTube", f"https://www.youtube.com/results?search_query={q_enc}"))
    links.append(("JioSaavn", f"https://www.jiosaavn.com/search/{q_path}"))
    links.append(("Gaana", f"https://gaana.com/search/{q_path}"))
    links.append(("Amazon Music", f"https://music.amazon.com/search/{q_enc}"))
    return links
