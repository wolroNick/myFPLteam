"""Konsensus między kanałami: ilu różnych autorów poleca danego zawodnika w danej roli."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable

CATEGORIES = ("captains", "buy", "sell", "keep", "avoid")

# "GW12", "Gameweek 12", "kolejka 12", także zakresy typu "GW12-15"
TITLE_GW = re.compile(r"\b(?:GW|Gameweek|kolejk\w*)\s*#?(\d{1,2})(?!\d)(?:\s*[-–]\s*(?:GW)?\s*(\d{1,2})(?!\d))?", re.I)


def title_is_outdated(title: str, gw: int) -> bool:
    """True, gdy tytuł wymienia wyłącznie kolejki wcześniejsze niż `gw`."""
    numbers = [int(n) for match in TITLE_GW.findall(title) for n in match if n]
    return bool(numbers) and max(numbers) < gw


def counts_for(video: dict, gw: int) -> bool:
    """Czy streszczony film zajmuje miejsce w limicie kanału: o FPL i nie o wcześniejszej kolejce."""
    ins = video["insights"]
    return bool(ins["relevant"]) and (ins.get("gameweek") is None or ins["gameweek"] >= gw)


def pick_videos(metas: list[dict], gw: int, limit: int, load: Callable[[dict], dict | None]) -> list[dict]:
    """Z każdego kanału bierze maksymalnie `limit` najnowszych filmów dotyczących kolejki `gw`.

    `load(meta)` zwraca None (filmu nie da się przetworzyć - nie zajmuje miejsca), rekord ze streszczeniem
    ("insights" - liczy się, jeśli dotyczy kolejki) albo sam `meta` (czeka na streszczenie - zajmuje miejsce).
    Zwraca obejrzane filmy; starsze od wypełniających limit w ogóle nie są ładowane.
    """
    channels: dict[str, list[dict]] = {}
    for v in metas:
        channels.setdefault(v["channel"], []).append(v)
    picked = []
    for videos in channels.values():
        taken = 0
        for v in sorted(videos, key=lambda v: dt.datetime.fromisoformat(v["published"]), reverse=True):
            if taken >= limit:
                break
            if title_is_outdated(v["title"], gw):
                continue
            rec = load(v)
            if rec is None:
                continue
            picked.append(v)
            if "insights" not in rec or counts_for(rec, gw):
                taken += 1
    return picked


def split_outdated(videos: list[dict], gw: int) -> tuple[list[dict], list[dict]]:
    """Dzieli filmy na (aktualne, dotyczące wcześniejszej kolejki niż `gw`).

    Filtr po dacie publikacji nie wystarcza: transmisje deadline'owe mają datę tuż po deadline'ie.
    Film bez rozpoznanej kolejki (gameweek=None) uznajemy za aktualny.
    """
    current, outdated = [], []
    for v in videos:
        video_gw = (v.get("insights") or {}).get("gameweek")
        (outdated if video_gw is not None and video_gw < gw else current).append(v)
    return current, outdated


def consensus(videos: list[dict]) -> dict[str, list[dict]]:
    """videos: [{'channel','id','title','insights': {...}}] -> {kategoria: [{player_id, channels, mentions}]}"""
    out: dict[str, list[dict]] = {}
    for cat in CATEGORIES:
        by_player: dict[int, dict] = {}
        for v in videos:
            ins = v.get("insights") or {}
            if not ins.get("relevant"):
                continue
            for rank, note in enumerate(ins.get(cat, [])):
                e = by_player.setdefault(note["player_id"], {"player_id": note["player_id"], "channels": {}, "mentions": []})
                e["channels"].setdefault(v["channel"], rank)  # najlepsza (pierwsza) pozycja per kanał
                e["mentions"].append({"channel": v["channel"], "video_id": v["id"], "reason": note["reason"]})
        rows = []
        for e in by_player.values():
            rows.append({**e, "channels": sorted(e["channels"]), "count": len(e["channels"])})
        out[cat] = sorted(rows, key=lambda r: (-r["count"], r["player_id"]))
    return out


def news(videos: list[dict]) -> dict[int, list[dict]]:
    res: dict[int, list[dict]] = {}
    for v in videos:
        ins = v.get("insights") or {}
        if ins.get("relevant"):
            for n in ins.get("news", []):
                res.setdefault(n["player_id"], []).append({"channel": v["channel"], "reason": n["reason"]})
    return res
