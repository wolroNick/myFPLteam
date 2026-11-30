"""Orkiestracja: filmy -> transkrypcje -> ekstrakcja -> konsensus -> rekomendacja -> raport + strona."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path

from . import aggregate, fpl, llm, site, youtube

VIDEOS = Path("data/videos")
REPORTS = Path("data/reports")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def load_config() -> dict:
    return json.loads(Path("config.json").read_text("utf-8"))


def make_client():
    import anthropic

    return anthropic.Anthropic()


# --- ingest ---
def collect_videos(cfg: dict, g: fpl.Game, client, *, fetch_only: bool = False):
    """Zwraca (przetworzone filmy, lista brakujących)."""
    since = g.window_start()
    roster = g.roster_text() if not fetch_only else ""
    done, missing = [], []
    VIDEOS.mkdir(parents=True, exist_ok=True)
    for ch in cfg["channels"]:
        try:
            vids = youtube.latest_videos(ch, since)
        except Exception as ex:  # noqa: BLE001
            missing.append({"channel": ch["name"], "title": "(feed RSS)", "url": "", "reason": f"RSS: {ex}"})
            continue
        log(f"[{ch['name']}] {len(vids)} filmów od {since:%Y-%m-%d %H:%M}")
        for v in vids:
            cache = VIDEOS / f"{v['id']}.json"
            if cache.exists() and not fetch_only:
                done.append(json.loads(cache.read_text("utf-8")))
                continue
            try:
                text = youtube.get_transcript(v["id"], cfg["transcript_langs"])
            except youtube.TranscriptUnavailable as ex:
                log(f"  ! brak transkrypcji {v['id']}: {ex}")
                missing.append({**v, "reason": f"brak transkrypcji: {ex}"})
                continue
            if fetch_only:
                log(f"  + transkrypcja {v['id']} ({len(text)} znaków)")
                continue
            text = text[: cfg["max_transcript_chars"]]
            try:
                ins = llm.extract_video(client, cfg["extract_model"], roster, v, text)
            except Exception as ex:  # noqa: BLE001
                log(f"  ! ekstrakcja {v['id']}: {ex}")
                missing.append({**v, "reason": f"ekstrakcja nie powiodła się: {ex}"})
                continue
            rec = {**v, "insights": ins.model_dump()}
            cache.write_text(json.dumps(rec, ensure_ascii=False, indent=1), "utf-8")
            done.append(rec)
            log(f"  + {v['id']} relevant={ins.relevant} {v['title'][:60]}")
    return done, missing


# --- kontekst dla doradcy ---
def build_context(g: fpl.Game, squad: dict, videos: list[dict], cons: dict, fx: dict) -> tuple[str, set[int]]:
    squad_ids = [p["id"] for p in squad["players"]]
    mentioned = {r["player_id"] for cat in cons.values() for r in cat}
    mentioned |= {pid for pid in aggregate.news(videos)}
    mentioned = {p for p in mentioned if p in g.players}
    t = g.target
    L = [
        f"# Kolejka {t['id']} (deadline {t['deadline_time']})",
        f"Drużyna: {squad['entry_name']} | bank {fpl.money(squad['bank'])} | darmowe transfery: {squad['free_transfers']}"
        f" (już wykonane transfery na tę kolejkę: {squad['pending_transfers']}) | dostępne chipy: {', '.join(squad['chips_available']) or 'brak'}",
        "",
        "## Skład użytkownika (id | zawodnik | forma | ep_next | ... ; S=podstawowy, Ł=ławka, (C)=kapitan)",
    ]
    for p in squad["players"]:
        tag = ("S" if p["starter"] else "Ł") + (" (C)" if p["captain"] else "")
        L.append(fpl.player_line(g, p["id"], fx, f" [{tag}, sprzedaż {fpl.money(p['sell_price'])}]"))
    L += ["", "## Konsensus kanałów (liczba RÓŻNYCH kanałów; w nawiasie powody)"]
    for cat, label in [("captains", "KAPITAN"), ("buy", "KUP"), ("sell", "SPRZEDAJ"), ("keep", "TRZYMAJ"), ("avoid", "UNIKAJ")]:
        L.append(f"### {label}")
        rows = cons[cat]
        if not rows:
            L.append("(brak)")
        for r in rows[:15]:
            if r["player_id"] not in g.players:
                continue
            why = "; ".join(f"{m['channel']}: {m['reason']}" for m in r["mentions"][:4])
            L.append(f"- [{r['count']} kanałów: {', '.join(r['channels'])}] id={r['player_id']} {g.label(r['player_id'])} - {why}")
    L += ["", "## Newsy z filmów (kontuzje, rotacje, konferencje)"]
    nw = aggregate.news(videos)
    for pid, items in nw.items():
        if pid in g.players:
            L.append(f"- id={pid} {g.name(pid)}: " + "; ".join(f"{i['channel']}: {i['reason']}" for i in items[:3]))
    if not nw:
        L.append("(brak)")
    L += ["", "## Dane o wspomnianych zawodnikach spoza Twojego składu"]
    for pid in sorted(mentioned - set(squad_ids)):
        L.append(fpl.player_line(g, pid, fx))
    L += ["", "## Podsumowania filmów"]
    for v in videos:
        ins = v["insights"]
        if ins["relevant"]:
            L.append(f"- [{v['channel']}] {v['title']}: {ins['summary']}" + (f" Plany autora: {ins['own_plans']}" if ins.get("own_plans") else ""))
    if not any(v["insights"]["relevant"] for v in videos):
        L.append("(brak istotnych filmów - rekomendacja wyłącznie na podstawie danych FPL; zaznacz to wyraźnie)")
    allowed = set(squad_ids) | mentioned
    return "\n".join(L), allowed


def validate(g: fpl.Game, squad: dict, advice: dict, allowed: set[int]) -> list[str]:
    """Sprawdza legalność transferów i zwraca ostrzeżenia."""
    warns = []
    ids = [p["id"] for p in squad["players"]]
    sell = {p["id"]: p["sell_price"] for p in squad["players"]}
    bank = squad["bank"]
    for i, t in enumerate(advice["transfers"], 1):
        o, n = t["out_id"], t["in_id"]
        if o not in ids:
            warns.append(f"Transfer {i}: {g.name(o)} nie jest w Twoim składzie")
            continue
        if n not in g.players:
            warns.append(f"Transfer {i}: nieznany zawodnik id={n}")
            continue
        if n in ids:
            warns.append(f"Transfer {i}: {g.name(n)} jest już w Twoim składzie")
            continue
        if g.players[o]["element_type"] != g.players[n]["element_type"]:
            warns.append(f"Transfer {i}: różne pozycje ({g.name(o)} -> {g.name(n)})")
        bank += sell[o] - g.players[n]["now_cost"]
        if bank < 0:
            warns.append(f"Transfer {i}: przekroczony budżet o {fpl.money(-bank)}")
        ids[ids.index(o)] = n
        sell[n] = g.players[n]["now_cost"]
        if g.players[n]["status"] in ("i", "u", "s") or (g.players[n]["chance_of_playing_next_round"] or 100) < 75:
            warns.append(f"Transfer {i}: {g.name(n)} ma problem ze zdrowiem/dostępnością: {g.players[n]['news'] or g.players[n]['status']}")
    from collections import Counter

    for club, c in Counter(g.players[i]["team"] for i in ids).items():
        if c > 3:
            warns.append(f"Po transferach masz {c} zawodników z {g.teams[club]['short_name']} (limit 3)")
    extra = max(len(advice["transfers"]) - squad["free_transfers"], 0)
    if extra:
        warns.append(f"Hit: {extra * 4} pkt kary ({len(advice['transfers'])} transferów przy {squad['free_transfers']} FT)")
    for key in ("captain_id", "vice_captain_id"):
        if advice[key] not in {p["id"] for p in squad["players"]}:
            warns.append(f"{key} ({g.name(advice[key])}) nie jest w Twoim składzie")
    return warns


def resolve(g: fpl.Game, advice: dict) -> dict:
    """Dodaje nazwy zawodników, żeby raport był samowystarczalny."""
    def card(pid):
        return {"id": pid, "label": g.label(pid)} if pid in g.players else {"id": pid, "label": f"?{pid}"}

    a = dict(advice)
    a["transfers"] = [{**t, "out": card(t["out_id"]), "in": card(t["in_id"])} for t in advice["transfers"]]
    a["captain"], a["vice_captain"] = card(advice["captain_id"]), card(advice["vice_captain_id"])
    a["watchlist"] = [{**w, "player": card(w["player_id"])} for w in advice["watchlist"]]
    return a


def input_hash(g, squad, videos) -> str:
    news = sorted((p["id"], g.players[p["id"]]["news"], g.players[p["id"]]["chance_of_playing_next_round"]) for p in squad["players"])
    blob = json.dumps([sorted(v["id"] for v in videos), [p["id"] for p in squad["players"]], squad["bank"], squad["free_transfers"], news], default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def run(force: bool = False) -> int:
    cfg = load_config()
    g = fpl.Game.load()
    t = g.target
    hours = (fpl.parse_time(t["deadline_time"]) - dt.datetime.now(dt.timezone.utc)).total_seconds() / 3600
    log(f"Cel: GW{t['id']}, deadline za {hours:.1f} h")
    if not force and hours > cfg["run_window_hours"]:
        log(f"Deadline dalej niż {cfg['run_window_hours']} h - pomijam (użyj --force).")
        return 0
    client = make_client()
    videos, missing = collect_videos(cfg, g, client)
    squad = fpl.load_squad(g, cfg["entry_id"], cfg["free_transfers"])
    h = input_hash(g, squad, videos)
    path = REPORTS / f"gw{t['id']}.json"
    if path.exists() and not force and json.loads(path.read_text("utf-8")).get("input_hash") == h:
        log("Dane wejściowe bez zmian od ostatniego raportu - pomijam.")
        return 0

    fx = g.fixtures(t["id"])
    cons = aggregate.consensus(videos)
    context, allowed = build_context(g, squad, videos, cons, fx)
    advice = llm.advise(client, cfg["advice_model"], context).model_dump()
    warns = validate(g, squad, advice, allowed)
    report = {
        "gw": t["id"],
        "deadline": t["deadline_time"],
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "input_hash": h,
        "squad": {**{k: v for k, v in squad.items() if k != "players"},
                  "players": [{**p, "label": g.label(p["id"])} for p in squad["players"]]},
        "videos": [{k: v[k] for k in ("id", "channel", "title", "published", "url")} | {"insights": v["insights"]} for v in videos],
        "missing_videos": missing,
        "consensus": {cat: [{**r, "label": g.label(r["player_id"]) if r["player_id"] in g.players else "?"} for r in rows[:12]] for cat, rows in cons.items()},
        "advice": resolve(g, advice),
        "warnings": warns,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    site.build()
    log(f"Raport zapisany: {path} | ostrzeżenia: {len(warns)} | brakujące filmy: {len(missing)}")
    return 0


def fetch() -> int:
    cfg = load_config()
    g = fpl.Game.load()
    collect_videos(cfg, g, None, fetch_only=True)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fpl_advisor")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="pełny pipeline (ekstrakcja + rekomendacja + strona)")
    r.add_argument("--force", action="store_true", help="ignoruj okno czasowe i cache wejścia")
    sub.add_parser("fetch", help="tylko pobierz transkrypcje do data/transcripts (np. lokalnie)")
    sub.add_parser("site", help="przebuduj stronę z istniejących raportów")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(a.force)
    if a.cmd == "fetch":
        return fetch()
    site.build()
    return 0
