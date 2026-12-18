"""Orkiestracja: filmy -> transkrypcje -> ekstrakcja -> konsensus -> rekomendacja -> raport + strona."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from . import aggregate, fpl, llm, site, youtube

VIDEOS = Path("data/videos")
REPORTS = Path("data/reports")
WORK = Path("work")  # katalog roboczy trybu lokalnego (poza gitem)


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
    roster = g.roster_text() if not fetch_only else ""
    metas, missing = _list_window(cfg, g)
    done = []
    VIDEOS.mkdir(parents=True, exist_ok=True)

    def load(v: dict) -> dict | None:
        cache = VIDEOS / f"{v['id']}.json"
        if cache.exists() and not fetch_only:
            done.append(json.loads(cache.read_text("utf-8")))
            return done[-1]
        try:
            text = youtube.get_transcript(v["id"], cfg["transcript_langs"])
        except youtube.TranscriptUnavailable as ex:
            log(f"  ! brak transkrypcji {v['id']}: {ex}")
            missing.append({**v, "reason": f"brak transkrypcji: {ex}"})
            return None
        if fetch_only:
            log(f"  + transkrypcja {v['id']} ({len(text)} znaków)")
            return None
        text = text[: cfg["max_transcript_chars"]]
        try:
            ins = llm.extract_video(client, cfg["extract_model"], roster, v, text)
        except Exception as ex:  # noqa: BLE001
            log(f"  ! ekstrakcja {v['id']}: {ex}")
            missing.append({**v, "reason": f"ekstrakcja nie powiodła się: {ex}"})
            return None
        rec = {**v, "insights": ins.model_dump()}
        cache.write_text(json.dumps(rec, ensure_ascii=False, indent=1), "utf-8")
        done.append(rec)
        log(f"  + {v['id']} relevant={ins.relevant} {v['title'][:60]}")
        return rec

    if fetch_only:  # cache transkrypcji bez limitu - `run` może potrzebować starszych filmów na zastępstwo
        for v in metas:
            load(v)
    else:
        aggregate.pick_videos(metas, g.target["id"], _channel_limit(cfg), load)
    return done, missing


def _channel_limit(cfg: dict) -> int:
    return cfg.get("max_videos_per_channel", 2)


# --- tryb lokalny (Claude Code zamiast API) ---
def _list_window(cfg: dict, g: fpl.Game):
    since = g.window_start()
    metas, errors = [], []
    for ch in cfg["channels"]:
        try:
            vids = youtube.latest_videos(ch, since)
        except Exception as ex:  # noqa: BLE001
            errors.append({"channel": ch["name"], "title": "(feed RSS)", "url": "", "reason": f"RSS: {ex}"})
            continue
        log(f"[{ch['name']}] {len(vids)} filmów od {since:%Y-%m-%d %H:%M}")
        metas += vids
    return metas, errors


def check_insights(g: fpl.Game, ins: llm.VideoInsights) -> list[str]:
    notes = [*ins.captains, *ins.buy, *ins.sell, *ins.keep, *ins.avoid, *ins.news]
    return [f"nieznane player_id={n.player_id}" for n in notes if n.player_id not in g.players]


def prepare() -> int:
    """Pobiera dane, transkrypcje i przygotowuje pliki w work/ dla Claude Code."""
    cfg = load_config()
    g = fpl.Game.load()
    metas, missing = _list_window(cfg, g)
    pending_dir = WORK / "pending"
    for d in (pending_dir, WORK / "out"):
        shutil.rmtree(d, ignore_errors=True)
    for d in (pending_dir, WORK / "out"):
        d.mkdir(parents=True, exist_ok=True)
    pending = []

    def load(v: dict) -> dict | None:
        cache = VIDEOS / f"{v['id']}.json"
        if cache.exists():
            return json.loads(cache.read_text("utf-8"))
        try:
            text = youtube.get_transcript(v["id"], cfg["transcript_langs"])
        except youtube.TranscriptUnavailable as ex:
            log(f"  ! brak transkrypcji {v['id']} ({v['channel']}): {ex}")
            missing.append({**v, "reason": f"brak transkrypcji: {ex}"})
            return None
        header = f"# {v['title']}\nKanał: {v['channel']}\nOpublikowano: {v['published']}\nURL: {v['url']}\n\nTRANSKRYPCJA:\n"
        (pending_dir / f"{v['id']}.md").write_text(header + text[: cfg["max_transcript_chars"]], "utf-8")
        pending.append(v["id"])
        return v

    in_window = len(metas)
    metas = aggregate.pick_videos(metas, g.target["id"], _channel_limit(cfg), load)
    roster = g.roster_text()
    (WORK / "extract_instructions.md").write_text(llm.EXTRACT_SYSTEM.format(roster=roster), "utf-8")
    (WORK / "advice_instructions.md").write_text(llm.ADVICE_SYSTEM, "utf-8")
    (WORK / "schema_video.json").write_text(json.dumps(llm.VideoInsights.model_json_schema(), ensure_ascii=False, indent=1), "utf-8")
    (WORK / "schema_advice.json").write_text(json.dumps(llm.Advice.model_json_schema(), ensure_ascii=False, indent=1), "utf-8")
    (WORK / "status.json").write_text(json.dumps({"gw": g.target["id"], "videos": metas, "missing": missing}, ensure_ascii=False, indent=1), "utf-8")
    log(f"\nGW{g.target['id']}: filmów w oknie {in_window}, wybrane {len(metas)} (limit {_channel_limit(cfg)} na kanał), "
        f"do streszczenia {len(pending)}, bez transkrypcji {len(missing)}")
    print(json.dumps({"gw": g.target["id"], "pending": pending, "missing": [m["url"] or m["reason"] for m in missing]}, ensure_ascii=False))
    return 0


def ingest(ids: list[str] | None = None) -> int:
    """Waliduje work/out/<id>.json i zapisuje do data/videos/. Zwraca 1 przy błędach."""
    g = fpl.Game.load()
    status = json.loads((WORK / "status.json").read_text("utf-8"))
    meta = {v["id"]: v for v in status["videos"]}
    files = [WORK / "out" / f"{i}.json" for i in ids] if ids else sorted((WORK / "out").glob("*.json"))
    bad = 0
    VIDEOS.mkdir(parents=True, exist_ok=True)
    for f in files:
        vid = f.stem
        try:
            ins = llm.VideoInsights.model_validate_json(f.read_text("utf-8"))
            problems = check_insights(g, ins)
            if vid not in meta:
                problems.append("nieznane id filmu (brak w status.json)")
        except Exception as ex:  # noqa: BLE001
            problems = [str(ex)[:600]]
        if problems:
            bad += 1
            log(f"BŁĄD {vid}: {'; '.join(problems)}")
            continue
        (VIDEOS / f"{vid}.json").write_text(json.dumps({**meta[vid], "insights": ins.model_dump()}, ensure_ascii=False, indent=1), "utf-8")
        log(f"OK {vid}: relevant={ins.relevant}")
    return 1 if bad else 0


def _assemble(cfg: dict, g: fpl.Game):
    status = json.loads((WORK / "status.json").read_text("utf-8"))
    if status["gw"] != g.target["id"]:
        raise RuntimeError(f"work/status.json dotyczy GW{status['gw']}, a celem jest GW{g.target['id']} - uruchom `prepare` ponownie")
    videos, missing = [], list(status["missing"])
    for v in status["videos"]:
        f = VIDEOS / f"{v['id']}.json"
        if f.exists():
            videos.append(json.loads(f.read_text("utf-8")))
        elif not any(m.get("id") == v["id"] for m in missing):
            missing.append({**v, "reason": "film nie został przetworzony"})
    videos, outdated = _drop_outdated(videos, g.target["id"])
    squad = fpl.load_squad(g, cfg["entry_id"], cfg["free_transfers"])
    fx = g.fixtures(g.target["id"])
    cons = aggregate.consensus(videos)
    context, allowed = build_context(g, squad, videos, cons, fx)
    return videos, outdated, missing, squad, cons, context, allowed


def _drop_outdated(videos: list[dict], gw: int) -> tuple[list[dict], list[dict]]:
    current, outdated = aggregate.split_outdated(videos, gw)
    for v in outdated:
        log(f"  - pomijam {v['id']} ({v['channel']}): dotyczy GW{v['insights']['gameweek']}, cel to GW{gw}")
    return current, outdated


def context_cmd() -> int:
    cfg = load_config()
    g = fpl.Game.load()
    *_, context, _ = _assemble(cfg, g)
    (WORK / "context.md").write_text(context, "utf-8")
    log(f"Zapisano work/context.md ({len(context)} znaków)")
    return 0


def finish(push: bool = False) -> int:
    cfg = load_config()
    g = fpl.Game.load()
    videos, outdated, missing, squad, cons, context, allowed = _assemble(cfg, g)
    advice = llm.Advice.model_validate_json((WORK / "advice.json").read_text("utf-8")).model_dump()
    unknown = [i for i in [advice["captain_id"], advice["vice_captain_id"], *[x for t in advice["transfers"] for x in (t["out_id"], t["in_id"])]] if i not in g.players]
    if unknown:
        log(f"BŁĄD: nieznane id zawodników w advice.json: {unknown}")
        return 1
    write_report(g, squad, videos, missing, cons, advice, allowed, input_hash(g, squad, videos), outdated)
    if push:
        publish()
    return 0


def publish() -> None:
    import subprocess

    subprocess.run(["git", "add", "data", "docs"], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        log("Brak zmian do wypchnięcia")
        return
    subprocess.run(["git", "commit", "-m", f"Raport FPL {dt.datetime.now():%Y-%m-%d %H:%M}"], check=True)
    subprocess.run(["git", "push"], check=True)
    log("Wypchnięto do repo")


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


def write_report(g, squad, videos, missing, cons, advice, allowed, h, outdated=()) -> None:
    t = g.target
    warns = validate(g, squad, advice, allowed)
    report = {
        "gw": t["id"],
        "deadline": t["deadline_time"],
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "input_hash": h,
        "squad": {**{k: v for k, v in squad.items() if k != "players"},
                  "players": [{**p, "label": g.label(p["id"])} for p in squad["players"]]},
        "videos": [{k: v[k] for k in ("id", "channel", "title", "published", "url")} | {"insights": v["insights"]} for v in videos],
        "outdated_videos": [{k: v[k] for k in ("id", "channel", "title", "published", "url")} | {"gameweek": v["insights"]["gameweek"]} for v in outdated],
        "missing_videos": missing,
        "consensus": {cat: [{**r, "label": g.label(r["player_id"]) if r["player_id"] in g.players else "?"} for r in rows[:12]] for cat, rows in cons.items()},
        "advice": resolve(g, advice),
        "warnings": warns,
    }
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"gw{t['id']}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    site.build()
    log(f"Raport zapisany: {path} | ostrzeżenia: {len(warns)} | brakujące filmy: {len(missing)}")
    for w in warns:
        log(f"  ! {w}")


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
    videos, outdated = _drop_outdated(videos, t["id"])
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
    write_report(g, squad, videos, missing, cons, advice, allowed, h, outdated)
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
    sub.add_parser("prepare", help="[tryb lokalny] pobierz dane i transkrypcje do work/")
    i = sub.add_parser("ingest", help="[tryb lokalny] zwaliduj work/out/<id>.json i zapisz do data/videos")
    i.add_argument("ids", nargs="*")
    sub.add_parser("context", help="[tryb lokalny] zbuduj work/context.md dla rekomendacji")
    f = sub.add_parser("finish", help="[tryb lokalny] zwaliduj work/advice.json, zbuduj raport i stronę")
    f.add_argument("--push", action="store_true", help="commit + push data/ i docs/")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(a.force)
    if a.cmd == "fetch":
        return fetch()
    if a.cmd == "prepare":
        return prepare()
    if a.cmd == "ingest":
        return ingest(a.ids)
    if a.cmd == "context":
        return context_cmd()
    if a.cmd == "finish":
        return finish(a.push)
    site.build()
    return 0
