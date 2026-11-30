"""Wywołania Claude: ekstrakcja danych z filmu i końcowa rekomendacja (structured outputs)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PlayerNote(BaseModel):
    player_id: int = Field(description="ID zawodnika z listy FPL")
    reason: str = Field(description="Uzasadnienie autora filmu, max ~15 słów, po polsku")


class VideoInsights(BaseModel):
    relevant: bool = Field(description="Czy film zawiera porady/analizę dotyczącą decyzji w FPL")
    gameweek: int | None = Field(description="Numer kolejki, do której film się odnosi, jeśli podano")
    summary: str = Field(description="2-3 zdania po polsku: najważniejsze wnioski z filmu")
    captains: list[PlayerNote] = Field(description="Polecani kapitanowie, od najbardziej polecanego")
    buy: list[PlayerNote] = Field(description="Polecani do kupienia")
    sell: list[PlayerNote] = Field(description="Polecani do sprzedania")
    keep: list[PlayerNote] = Field(description="Polecani do trzymania mimo wątpliwości")
    avoid: list[PlayerNote] = Field(description="Odradzani do kupna")
    news: list[PlayerNote] = Field(description="Fakty: kontuzje, rotacje, konferencje prasowe")
    chips: list[str] = Field(description="Porady dot. chipów, po polsku")
    own_plans: str | None = Field(description="Co autor planuje zrobić we własnej drużynie")


class Transfer(BaseModel):
    out_id: int
    in_id: int
    reason: str = Field(description="Po polsku, konkretnie, z odwołaniem do kanałów i danych")
    confidence: Literal["wysoka", "średnia", "niska"]


class Advice(BaseModel):
    headline: str = Field(description="Jedno zdanie: główna rekomendacja na kolejkę")
    transfers: list[Transfer] = Field(description="Rekomendowane transfery; pusta lista = nie rób transferów")
    transfer_strategy: str = Field(description="Czy robić transfery/hit, czy rolować FT - uzasadnienie")
    captain_id: int
    vice_captain_id: int
    captain_reason: str
    chip: str | None = Field(description="Chip do użycia w tej kolejce albo null")
    chip_reason: str | None
    watchlist: list[PlayerNote] = Field(description="Zawodnicy do sprawdzenia tuż przed deadline'em (newsy, konferencje)")
    disagreements: str = Field(description="Gdzie kanały się różnią i jak to rozstrzygnięto")
    risks: str = Field(description="Główne ryzyka i niepewności tej rekomendacji")


EXTRACT_SYSTEM = """Analizujesz transkrypcje filmów z YouTube o Fantasy Premier League (FPL).
Wyciągasz WYŁĄCZNIE to, co autor faktycznie mówi - nie dodawaj własnych opinii.
Transkrypcje są automatyczne i często przekręcają nazwiska; dopasuj każdego wspomnianego zawodnika do
listy poniżej (format id|nazwa|klub|pozycja[|pełne imię]) i zwracaj player_id. Jeśli nie masz pewności,
kogo autor miał na myśli, pomiń wpis. relevant=false, jeśli film nie zawiera porad dotyczących FPL
(np. ogólny podcast o lidze lub wyniki reprezentacji). Wszystkie teksty pisz po polsku.

LISTA ZAWODNIKÓW:
{roster}"""

ADVICE_SYSTEM = """Jesteś doradcą FPL. Dostajesz: skład użytkownika, jego budżet i darmowe transfery,
terminarz, dane o formie i kontuzjach oraz skonsolidowane opinie kilku kanałów YouTube.
Zasady:
- Używaj wyłącznie ID zawodników podanych w kontekście. Nie wymyślaj danych.
- Transfer musi być legalny: ten sam typ pozycji, mieści się w budżecie (bank + cena sprzedaży - cena zakupu),
  maks. 3 zawodników z jednego klubu. Hit kosztuje 4 pkt - proponuj go tylko, gdy zysk wyraźnie go przewyższa.
- Konsensus kanałów jest ważnym sygnałem, ale nie rozstrzyga: porównaj go z formą, ep_next, terminarzem
  i newsami o kontuzjach. Jeśli kanały się nie zgadzają albo danych jest mało - powiedz to wprost.
- Rekomendacja jest doradcza; ostateczną decyzję podejmuje użytkownik. Pisz po polsku, konkretnie."""


def _call_parse(client, model: str, system, user: str, fmt, max_tokens: int = 16000):
    resp = client.messages.parse(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_format=fmt,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"Model odmówił odpowiedzi: {getattr(resp, 'stop_details', None)}")
    if resp.parsed_output is None:
        raise RuntimeError(f"Brak sparsowanej odpowiedzi (stop_reason={resp.stop_reason})")
    return resp.parsed_output


def extract_video(client, model: str, roster: str, meta: dict, transcript: str) -> VideoInsights:
    system = [
        {"type": "text", "text": EXTRACT_SYSTEM.format(roster=roster), "cache_control": {"type": "ephemeral"}}
    ]
    user = (
        f"Kanał: {meta['channel']}\nTytuł: {meta['title']}\nOpublikowano: {meta['published']}\n\n"
        f"TRANSKRYPCJA:\n{transcript}"
    )
    return _call_parse(client, model, system, user, VideoInsights)


def advise(client, model: str, context: str) -> Advice:
    return _call_parse(client, model, ADVICE_SYSTEM, context, Advice, max_tokens=16000)
