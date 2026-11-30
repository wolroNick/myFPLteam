"""Test trybu lokalnego: prepare -> (atrapa Claude pisze pliki) -> ingest -> context -> finish."""
import json, os, re, shutil, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp())
shutil.copy(ROOT / "config.json", tmp / "config.json")
os.chdir(tmp)

from fpl_advisor import fpl, pipeline, youtube  # noqa: E402

youtube.TRANSCRIPTS = tmp / "data/transcripts"
real = youtube.get_transcript
bad_vid = {"id": None}


def fake(vid, langs):
    if bad_vid["id"] is None:
        bad_vid["id"] = vid  # pierwszy film: symulujemy brak transkrypcji
    if vid == bad_vid["id"]:
        raise youtube.TranscriptUnavailable("symulowana blokada")
    return f"Kupujemy Haalanda. ({vid})"


youtube.get_transcript = fake
assert pipeline.main(["prepare"]) == 0
st = json.loads(Path("work/status.json").read_text())
pending = sorted(p.stem for p in Path("work/pending").glob("*.md"))
assert pending and len(st["missing"]) >= 1, (pending, st["missing"])
assert "Haaland" in Path("work/extract_instructions.md").read_text()
hid = int(re.search(r"^(\d+)\|Haaland\|", Path("work/extract_instructions.md").read_text(), re.M).group(1))

ex = json.loads(Path(ROOT / "tests/example_insights.json").read_text())
ex["captains"][0]["player_id"] = hid
ex["buy"][0]["player_id"] = hid
ex["gameweek"] = st["gw"]
assert len(pending) >= 3, pending
no_gw, old = pending[1], pending[-1]  # film bez numeru kolejki i film z poprzedniej kolejki
for i, vid in enumerate(pending):
    d = json.loads(json.dumps(ex))
    if vid == no_gw:
        d["gameweek"] = None
    if vid == old:
        d |= {"gameweek": st["gw"] - 1, "summary": "STARE-PODSUMOWANIE",
              "news": [{"player_id": hid, "reason": "STARY-NEWS"}]}
    if i == 0:
        d["buy"][0]["player_id"] = 99999999  # celowo błędne id
    Path(f"work/out/{vid}.json").write_text(json.dumps(d))
rc = pipeline.main(["ingest"])
assert rc == 1, "ingest powinien wykryć błędne id"
Path(f"work/out/{pending[0]}.json").write_text(json.dumps(ex | {"buy": [{"player_id": hid, "reason": "forma"}]}))
assert pipeline.main(["ingest", pending[0]]) == 0
assert pipeline.main(["context"]) == 0
ctx = Path("work/context.md").read_text()
assert "KAPITAN" in ctx and "Haaland" in ctx
assert "STARE-PODSUMOWANIE" not in ctx and "STARY-NEWS" not in ctx, "stara kolejka trafiła do kontekstu"

g = fpl.Game.load()
squad = fpl.load_squad(g, 1705384, None)
sq = [p["id"] for p in squad["players"]]
mid = next(i for i in sq if g.players[i]["element_type"] == 3)
cand = max((p for p in g.players.values() if p["element_type"] == 3 and p["id"] not in sq), key=lambda p: p["total_points"])
advice = {"headline": "Test", "transfers": [{"out_id": mid, "in_id": cand["id"], "reason": "test", "confidence": "średnia"}],
          "transfer_strategy": "t", "captain_id": sq[0], "vice_captain_id": sq[1], "captain_reason": "t", "chip": None,
          "chip_reason": None, "watchlist": [], "disagreements": "brak", "risks": "t"}
Path("work/advice.json").write_text(json.dumps(advice))
assert pipeline.main(["finish"]) == 0
html = Path("docs/index.html").read_text()
assert "Kolejka" in html and "Nieprzetworzone" in html and "Pominięte filmy" in html
rep = json.loads(Path(f"data/reports/gw{st['gw']}.json").read_text("utf-8"))
assert [v["id"] for v in rep["outdated_videos"]] == [old], rep["outdated_videos"]
used = {v["id"] for v in rep["videos"]}
assert old not in used and {no_gw, pending[0]} <= used, used
counted = {m["video_id"] for rows in rep["consensus"].values() for r in rows for m in r["mentions"]}
assert old not in counted and {no_gw, pending[0]} <= counted, counted
print("OK ->", tmp)
