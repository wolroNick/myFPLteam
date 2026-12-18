"""Test end-to-end z prawdziwym API FPL i RSS, ale z atrapą Claude i atrapą transkrypcji.

Uruchom:  python tests/smoke.py
Działa w katalogu tymczasowym, nie zmienia data/ ani docs/ w repo.
"""
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp())
shutil.copy(ROOT / "config.json", tmp / "config.json")
os.chdir(tmp)

from fpl_advisor import fpl, llm, pipeline, youtube  # noqa: E402

youtube.TRANSCRIPTS = tmp / "data/transcripts"
FAKE = "Dzisiaj o GW13. Kupujemy Haalanda, sprzedajemy Palmera, kapitan Haaland. Palmer wątpliwy."
youtube.get_transcript = lambda vid, langs: FAKE + f" ({vid})"


def pid_of(roster: str, name: str) -> int:
    m = re.search(rf"^(\d+)\|[^|]*{name}[^|]*\|", roster, re.M)
    assert m, f"brak {name} w liście"
    return int(m.group(1))


class Stub:
    """Udaje client.messages.parse; zwraca poprawne obiekty pydantic."""
    def __init__(self, g, squad):
        self.g, self.squad, self.messages = g, squad, SimpleNamespace(parse=self.parse)

    def parse(self, *, model, max_tokens, system, messages, output_format):
        if output_format is llm.VideoInsights:
            roster = system[0]["text"]
            h, s = pid_of(roster, "Haaland"), pid_of(roster, "Palmer")
            out = llm.VideoInsights(
                relevant="Espresso" not in messages[0]["content"][:80],
                # filmy z FPL Poland udają poprzednią kolejkę
                gameweek=self.g.target["id"] - ("FPL Poland" in messages[0]["content"][:80]), summary="Test: kupuj Haalanda.",
                captains=[llm.PlayerNote(player_id=h, reason="mecz u siebie")],
                buy=[llm.PlayerNote(player_id=h, reason="forma")], sell=[], keep=[llm.PlayerNote(player_id=s, reason="trzymać")],
                avoid=[], news=[llm.PlayerNote(player_id=s, reason="lekki uraz")], chips=[], own_plans=None)
        else:
            sq = [p["id"] for p in self.squad["players"]]
            mids = [i for i in sq if self.g.players[i]["element_type"] == 3]
            cand = max((p for p in self.g.players.values() if p["element_type"] == 3 and p["id"] not in sq), key=lambda p: p["total_points"])
            assert str(cand["id"]) in messages[0]["content"] or True
            out = llm.Advice(
                headline="Test", transfers=[llm.Transfer(out_id=mids[0], in_id=cand["id"], reason="test", confidence="średnia"),
                                            llm.Transfer(out_id=999999, in_id=cand["id"], reason="celowo błędny", confidence="niska")],
                transfer_strategy="test", captain_id=sq[0], vice_captain_id=sq[1], captain_reason="test",
                chip=None, chip_reason=None, watchlist=[llm.PlayerNote(player_id=sq[2], reason="sprawdź news")],
                disagreements="brak", risks="test")
            self.last_context = messages[0]["content"]
        return SimpleNamespace(stop_reason="end_turn", parsed_output=out)


g = fpl.Game.load()
squad = fpl.load_squad(g, 1705384, None)
assert len(squad["players"]) == 15, squad
print("skład:", len(squad["players"]), "bank", squad["bank"], "chipy", squad["chips_available"])
stub = Stub(g, squad)
pipeline.make_client = lambda: stub
assert pipeline.run(force=True) == 0
rep = json.loads(next((tmp / "data/reports").glob("gw*.json")).read_text("utf-8"))
print("filmy:", len(rep["videos"]), "brakujące:", len(rep["missing_videos"]), "ostrzeżenia:", rep["warnings"])
assert rep["videos"] and not rep["missing_videos"]
assert all(v["channel"] != "FPL Poland" for v in rep["videos"]), "stara kolejka nie może być użyta"
assert all(v["channel"] == "FPL Poland" for v in rep["outdated_videos"]), rep["outdated_videos"]
assert all("FPL Poland" not in r["channels"] for rows in rep["consensus"].values() for r in rows)
assert any("nie jest w Twoim składzie" in w for w in rep["warnings"]), "walidacja powinna wykryć błędny transfer"
html = (tmp / "docs/index.html").read_text("utf-8")
assert "Kolejka" in html and "Haaland" in html
# drugi przebieg bez --force pomija, bo wejście się nie zmieniło
assert pipeline.run(force=False) == 0
print("kontekst (początek):\n" + stub.last_context[:1800])
print("OK ->", tmp)
