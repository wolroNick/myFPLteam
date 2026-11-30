"""Dostęp do publicznego API Fantasy Premier League i budowanie kontekstu o Twojej drużynie."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import requests

BASE = "https://fantasy.premierleague.com/api"
POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}
_S = requests.Session()
_S.headers["User-Agent"] = "Mozilla/5.0 (personal fpl-advisor)"


def get(path: str):
    r = _S.get(f"{BASE}/{path}", timeout=30)
    r.raise_for_status()
    return r.json()


def parse_time(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


def money(tenths: int) -> str:
    return f"£{tenths / 10:.1f}m"


@dataclass
class Game:
    bootstrap: dict
    players: dict = field(default_factory=dict)
    teams: dict = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Game":
        b = get("bootstrap-static/")
        return cls(b, {p["id"]: p for p in b["elements"]}, {t["id"]: t for t in b["teams"]})

    # --- kolejki ---
    @property
    def current(self) -> dict | None:
        return next((e for e in self.bootstrap["events"] if e["is_current"]), None)

    @property
    def target(self) -> dict:
        t = next((e for e in self.bootstrap["events"] if e["is_next"]), None)
        if not t:
            raise RuntimeError("Brak kolejnej kolejki (koniec sezonu?)")
        return t

    def window_start(self) -> dt.datetime:
        """Filmy opublikowane po deadline'ie poprzedniej kolejki dotyczą następnej."""
        cur = self.current
        if cur:
            return parse_time(cur["deadline_time"])
        return dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)

    # --- zawodnicy ---
    def name(self, pid: int) -> str:
        p = self.players.get(pid)
        return p["web_name"] if p else f"?{pid}"

    def team(self, pid: int) -> str:
        return self.teams[self.players[pid]["team"]]["short_name"]

    def label(self, pid: int) -> str:
        p = self.players[pid]
        return f"{p['web_name']} ({self.team(pid)}, {POS[p['element_type']]}, {money(p['now_cost'])})"

    def roster_text(self) -> str:
        """Zwięzła lista 'id|nazwa|klub|poz' do dopasowania nazwisk z transkrypcji."""
        rows = []
        for p in sorted(self.players.values(), key=lambda p: -p["total_points"]):
            if p["minutes"] > 0 or float(p["selected_by_percent"]) >= 0.3:
                full = f"{p['first_name']} {p['second_name']}"
                alias = "" if full == p["web_name"] else f"|{full}"
                rows.append(f"{p['id']}|{p['web_name']}|{self.team(p['id'])}|{POS[p['element_type']]}{alias}")
        return "\n".join(rows)

    def fixtures(self, first_event: int, n: int = 4) -> dict[int, list[str]]:
        """team_id -> lista tekstów 'GW13 BOU(H,2)'."""
        out: dict[int, list[str]] = {t: [] for t in self.teams}
        for ev in range(first_event, min(first_event + n, 39)):
            for f in get(f"fixtures/?event={ev}"):
                th, ta = f["team_h"], f["team_a"]
                out[th].append(f"GW{ev} {self.teams[ta]['short_name']}(H,{f['team_h_difficulty']})")
                out[ta].append(f"GW{ev} {self.teams[th]['short_name']}(A,{f['team_a_difficulty']})")
        return out


def available_chips(g: Game, history: dict, target_id: int) -> list[str]:
    used = history.get("chips", [])
    res = []
    for c in g.bootstrap["chips"]:
        if not (c["start_event"] <= target_id <= c["stop_event"]):
            continue
        if any(u["name"] == c["name"] and c["start_event"] <= u["event"] <= c["stop_event"] for u in used):
            continue
        res.append(c["name"])
    return sorted(set(res))


def estimate_free_transfers(history: dict, max_ft: int = 5) -> int:
    """Szacuje FT na następną kolejkę z historii: +1 na kolejkę (maks. 5), tygodnie z chipem WC/FH nic nie zużywają."""
    chip_weeks = {c["event"] for c in history.get("chips", []) if c["name"] in ("wildcard", "freehit")}
    ft = 1
    for gw in history["current"]:
        used = 0 if gw["event"] in chip_weeks else gw["event_transfers"]
        ft = min(max(ft - used, 0) + 1, max_ft)
    return ft


def load_squad(g: Game, entry_id: int, free_transfers: int | None) -> dict:
    """Skład na następną kolejkę (z uwzględnieniem już wykonanych, oczekujących transferów)."""
    target = g.target
    cur = g.current["id"] if g.current else None
    if cur is None:
        raise RuntimeError("Sezon się nie zaczął - brak składu do analizy")
    picks = get(f"entry/{entry_id}/event/{cur}/picks/")
    transfers = get(f"entry/{entry_id}/transfers/")
    history = get(f"entry/{entry_id}/history/")
    info = get(f"entry/{entry_id}/")

    if free_transfers is None:
        free_transfers = estimate_free_transfers(history)
    ids = [p["element"] for p in picks["picks"]]
    bank = picks["entry_history"]["bank"]
    pending = [t for t in transfers if t["event"] == target["id"]]
    for t in pending:
        if t["element_out"] in ids:
            ids[ids.index(t["element_out"])] = t["element_in"]
        bank += t["element_out_cost"] - t["element_in_cost"]

    def purchase_price(pid: int) -> int:
        mine = [t for t in transfers if t["element_in"] == pid]
        if mine:
            return max(mine, key=lambda t: t["time"])["element_in_cost"]
        p = g.players[pid]
        return p["now_cost"] - p["cost_change_start"]

    def sell_price(pid: int) -> int:
        now, buy = g.players[pid]["now_cost"], purchase_price(pid)
        return buy + (now - buy) // 2 if now > buy else now

    cap = {p["element"]: p for p in picks["picks"]}
    return {
        "entry_name": info["name"],
        "overall_rank": picks["entry_history"]["overall_rank"],
        "total_points": picks["entry_history"]["total_points"],
        "bank": bank,
        "free_transfers": max(free_transfers - len(pending), 0),
        "pending_transfers": len(pending),
        "chips_available": available_chips(g, history, target["id"]),
        "players": [
            {
                "id": pid,
                "starter": cap.get(pid, {}).get("position", 99) <= 11,
                "captain": cap.get(pid, {}).get("is_captain", False),
                "sell_price": sell_price(pid),
            }
            for pid in ids
        ],
    }


def player_line(g: Game, pid: int, fx: dict[int, list[str]], extra: str = "") -> str:
    p = g.players[pid]
    chance = p["chance_of_playing_next_round"]
    news = (p["news"] or "").strip()
    flag = f" | NEWS: {news}" if news else ""
    if chance is not None and chance < 100:
        flag += f" | szansa gry {chance}%"
    return (
        f"{pid} | {g.label(pid)}{extra} | forma {p['form']} | ep_next {p['ep_next']} | "
        f"pkt {p['total_points']} | własność {p['selected_by_percent']}% | "
        f"mecze: {', '.join(fx[p['team']][:4]) or 'brak'}{flag}"
    )
