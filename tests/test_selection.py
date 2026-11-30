"""Test offline wyboru filmów: maks. N najnowszych na kanał, tylko dotyczące bieżącej kolejki.

Uruchom:  python tests/test_selection.py
"""
import datetime as dt
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fpl_advisor import aggregate, youtube  # noqa: E402

for title, outdated in [
    ("FPL GW12 DEADLINE STREAM", True),
    ("My team for Gameweek 12", True),
    ("Podsumowanie: kolejka 12", True),
    ("MY FPL GW13 TEAM SELECTION", False),
    ("GW12 review i plany na GW13", False),
    ("Terminarz GW12-15", False),
    ("Gameweek 12 - 14 fixtures", False),
    ("Buy Wirtz?", False),
    ("FPL - CPNT - S07E16", False),
]:
    assert aggregate.title_is_outdated(title, 13) is outdated, title


def meta(vid, channel, day, title="film"):
    return {"id": vid, "channel": channel, "title": title, "published": f"2026-11-{day:02d}T12:00:00+00:00"}


def done(video, relevant=True, gameweek=13):
    return {**video, "insights": {"relevant": relevant, "gameweek": gameweek}}


metas = [
    meta("a_old_title", "A", 30, "GW12 stream"),  # stary tytuł: nawet nie jest ładowany
    meta("a_offtopic", "A", 29),
    meta("a_prev_gw", "A", 28),
    meta("a_no_transcript", "A", 27),
    meta("a_oldest", "A", 24),
    meta("a_new", "A", 26),  # kolejność wejścia nie ma znaczenia
    meta("a_no_gw", "A", 25),
    meta("b_pending", "B", 30),
    meta("b_cached", "B", 29),
    meta("b_third", "B", 28),
    meta("c_only", "C", 30),
]
state = {
    "a_offtopic": lambda v: done(v, relevant=False),
    "a_prev_gw": lambda v: done(v, gameweek=12),
    "a_no_transcript": lambda v: None,
    "a_new": done,
    "a_no_gw": lambda v: done(v, gameweek=None),
    "b_pending": lambda v: v,
    "b_cached": done,
    "c_only": lambda v: v,
}
loaded = []


def load(v):
    loaded.append(v["id"])
    return state[v["id"]](v)


picked = [v["id"] for v in aggregate.pick_videos(metas, 13, 2, load)]
assert picked == ["a_offtopic", "a_prev_gw", "a_new", "a_no_gw", "b_pending", "b_cached", "c_only"], picked
assert not {"a_old_title", "a_oldest", "b_third"} & set(loaded), loaded

# Shorts są odrzucane już przy odczycie feedu RSS (po adresie /shorts/)
entry = ('<entry><yt:videoId>{0}</yt:videoId><title>{0}</title><link rel="alternate" href="https://www.youtube.com/{1}"/>'
         "<published>2026-11-29T12:00:00+00:00</published></entry>")
feed = ('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">'
        + entry.format("long", "watch?v=long") + entry.format("short", "shorts/short") + "</feed>")
youtube.requests.get = lambda *a, **k: SimpleNamespace(content=feed.encode(), raise_for_status=lambda: None)
since = dt.datetime(2026, 11, 27, tzinfo=dt.timezone.utc)
found = [v["id"] for v in youtube.latest_videos({"name": "A", "channel_id": "x"}, since)]
assert found == ["long"], found
print("OK")
