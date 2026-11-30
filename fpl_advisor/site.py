"""Generuje statyczną stronę (docs/) z raportów data/reports/*.json."""
from __future__ import annotations

import json
from html import escape as e
from pathlib import Path

REPORTS, DOCS = Path("data/reports"), Path("docs")

CSS = """
:root{--bg:#fff;--fg:#1c1f23;--mut:#667;--card:#f5f6f8;--line:#dde0e5;--acc:#37003c;--ok:#0a7d3e;--warn:#b45309}
@media(prefers-color-scheme:dark){:root{--bg:#14161a;--fg:#e8eaed;--mut:#9aa3ad;--card:#1d2026;--line:#2c313a;--acc:#c9a7ff;--ok:#4ade80;--warn:#fbbf24}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:16px}h1{font-size:1.5rem;margin:.6em 0 .2em}h2{font-size:1.15rem;margin:1.6em 0 .5em;color:var(--acc)}
.mut{color:var(--mut);font-size:.9rem}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:8px 0}
.warn{border-left:4px solid var(--warn)}.tr{display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}.out{color:#c0392b}.in{color:var(--ok)}
table{width:100%;border-collapse:collapse;font-size:.92rem}td,th{padding:5px 6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
nav a{margin-right:10px;color:var(--acc)}a{color:var(--acc)}.pill{display:inline-block;background:var(--line);border-radius:99px;padding:0 8px;font-size:.8rem}
details summary{cursor:pointer}
"""


def _page(title: str, body: str, nav: str) -> str:
    return (f'<!doctype html><html lang="pl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{e(title)}</title><style>{CSS}</style></head><body><main><nav>{nav}</nav>{body}</main></body></html>")


def _cons_table(rows: list[dict]) -> str:
    if not rows:
        return '<p class="mut">brak</p>'
    out = "<table><tr><th>Zawodnik</th><th>Kanały</th><th>Powody</th></tr>"
    for r in rows:
        why = "<br>".join(f"<b>{e(m['channel'])}</b>: {e(m['reason'])}" for m in r["mentions"][:3])
        out += f"<tr><td>{e(r['label'])}</td><td>{r['count']} ({e(', '.join(r['channels']))})</td><td>{why}</td></tr>"
    return out + "</table>"


def render(r: dict, nav: str) -> str:
    a = r["advice"]
    b = [f"<h1>Kolejka {r['gw']}</h1>",
         f'<p class="mut">Deadline: {e(r["deadline"])} · raport: {e(r["generated_at"])} · '
         f'bank {r["squad"]["bank"] / 10:.1f}m · FT: {r["squad"]["free_transfers"]} · chipy: {e(", ".join(r["squad"]["chips_available"]) or "brak")}</p>',
         f'<div class="card"><b>{e(a["headline"])}</b></div>']
    if r["warnings"]:
        b.append('<div class="card warn"><b>Do sprawdzenia</b><ul>' + "".join(f"<li>{e(w)}</li>" for w in r["warnings"]) + "</ul></div>")
    b.append("<h2>Transfery</h2>")
    if a["transfers"]:
        for t in a["transfers"]:
            b.append(f'<div class="card"><div class="tr"><span class="out">− {e(t["out"]["label"])}</span><span class="in">+ {e(t["in"]["label"])}</span>'
                     f'<span class="pill">pewność: {e(t["confidence"])}</span></div><div>{e(t["reason"])}</div></div>')
    else:
        b.append('<div class="card">Bez transferów.</div>')
    b.append(f'<p>{e(a["transfer_strategy"])}</p>')
    b.append(f'<h2>Kapitan</h2><div class="card"><b>C: {e(a["captain"]["label"])}</b> · VC: {e(a["vice_captain"]["label"])}<br>{e(a["captain_reason"])}</div>')
    if a.get("chip"):
        b.append(f'<h2>Chip</h2><div class="card"><b>{e(a["chip"])}</b><br>{e(a.get("chip_reason") or "")}</div>')
    if a["watchlist"]:
        b.append("<h2>Sprawdź tuż przed deadline'em</h2><ul>" + "".join(f'<li><b>{e(w["player"]["label"])}</b>: {e(w["reason"])}</li>' for w in a["watchlist"]) + "</ul>")
    b.append(f"<h2>Gdzie kanały się różnią</h2><p>{e(a['disagreements'])}</p><h2>Ryzyka</h2><p>{e(a['risks'])}</p>")
    names = {"captains": "Kapitan", "buy": "Kup", "sell": "Sprzedaj", "keep": "Trzymaj", "avoid": "Unikaj"}
    b.append("<h2>Konsensus kanałów</h2>")
    for k, n in names.items():
        b.append(f"<details {'open' if k in ('captains', 'buy') else ''}><summary><b>{n}</b></summary>{_cons_table(r['consensus'][k])}</details>")
    b.append("<h2>Filmy</h2>")
    for v in r["videos"]:
        ins = v["insights"]
        s = e(ins["summary"]) if ins["relevant"] else '<span class="mut">pominięty (nie dotyczy FPL)</span>'
        b.append(f'<div class="card"><b>{e(v["channel"])}</b> · <a href="{e(v["url"])}">{e(v["title"])}</a><br>{s}</div>')
    if r.get("outdated_videos"):  # starsze raporty nie mają tego pola
        b.append('<h2>Pominięte filmy (wcześniejsza kolejka)</h2><p class="mut">Nie liczą się do konsensusu, newsów ani rekomendacji.</p>')
        for v in r["outdated_videos"]:
            b.append(f'<div class="card"><b>{e(v["channel"])}</b> · <a href="{e(v["url"])}">{e(v["title"])}</a><br><span class="mut">dotyczy GW{v["gameweek"]}</span></div>')
    if r["missing_videos"]:
        b.append("<h2>Nieprzetworzone filmy</h2>")
        for m in r["missing_videos"]:
            b.append(f'<div class="card warn"><b>{e(m["channel"])}</b> · <a href="{e(m.get("url", ""))}">{e(m["title"])}</a><br><span class="mut">{e(str(m["reason"])[:300])}</span></div>')
    b.append('<h2>Twój skład</h2><table>' + "".join(
        f'<tr><td>{"S" if p["starter"] else "Ł"}</td><td>{e(p["label"])}{" (C)" if p["captain"] else ""}</td><td>sprzedaż {p["sell_price"] / 10:.1f}m</td></tr>'
        for p in r["squad"]["players"]) + "</table>")
    b.append('<p class="mut">Rekomendacja generowana automatycznie - ostateczna decyzja należy do Ciebie.</p>')
    return _page(f"FPL GW{r['gw']}", "".join(b), nav)


def build() -> None:
    DOCS.mkdir(exist_ok=True)
    reports = sorted((json.loads(p.read_text("utf-8")) for p in REPORTS.glob("gw*.json")), key=lambda r: -r["gw"])
    if not reports:
        (DOCS / "index.html").write_text(_page("FPL Advisor", "<h1>FPL Advisor</h1><p>Brak raportów.</p>", ""), "utf-8")
        return
    nav = "".join(f'<a href="gw{r["gw"]}.html">GW{r["gw"]}</a>' for r in reports)
    for r in reports:
        (DOCS / f"gw{r['gw']}.html").write_text(render(r, nav), "utf-8")
    (DOCS / "index.html").write_text(render(reports[0], nav), "utf-8")
