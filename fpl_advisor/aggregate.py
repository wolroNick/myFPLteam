"""Konsensus między kanałami: ilu różnych autorów poleca danego zawodnika w danej roli."""
from __future__ import annotations

CATEGORIES = ("captains", "buy", "sell", "keep", "avoid")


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
