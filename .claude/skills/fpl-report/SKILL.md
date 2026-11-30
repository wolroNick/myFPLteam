---
name: fpl-report
description: Generuje rekomendację FPL na następną kolejkę - pobiera dane i transkrypcje filmów z YouTube, streszcza je, liczy konsensus kanałów i publikuje stronę. Użyj, gdy użytkownik prosi o raport/rekomendację FPL przed kolejką.
---

# Raport FPL na następną kolejkę (tryb lokalny, bez klucza API)

Ty (Claude) robisz część "LLM" tego pipeline'u; skrypty `python -m fpl_advisor ...` robią resztę.
Pracuj w katalogu głównym repo. Rekomendacja jest doradcza - nigdy nie loguj się na konto FPL.

## 1. Przygotowanie

```bash
pip install -q -r requirements.txt   # tylko jeśli brakuje zależności
python -m fpl_advisor prepare
```

Ostatnia linia stdout to JSON: `{"gw":..., "pending":[id,...], "missing":[...]}`.
- `pending` - filmy z transkrypcją w `work/pending/<id>.md`, które trzeba streścić.
- `missing` - filmy bez transkrypcji (zostaną pokazane w raporcie jako nieprzetworzone). Jeśli są, powiedz o tym
  użytkownikowi na końcu; nie zgaduj ich treści.

## 2. Streszczenie każdego filmu z `pending`

Dla KAŻDEGO id uruchom osobnego subagenta (Agent tool), równolegle po kilka naraz, najtańszym dostępnym modelem
(`model: haiku`/`sonnet`), bo transkrypcje są długie i nie chcesz ich ładować do własnego kontekstu.
Prompt dla subagenta (podstaw `<ID>`):

> Przeczytaj `work/extract_instructions.md` (zasady + lista zawodników) i `work/schema_video.json` (schemat),
> potem transkrypcję `work/pending/<ID>.md`. Wyciągnij dane zgodnie z zasadami i zapisz WYŁĄCZNIE obiekt JSON
> zgodny ze schematem do `work/out/<ID>.json`. Uruchom `python -m fpl_advisor ingest <ID>`; jeśli wypisze BŁĄD,
> popraw plik i uruchom ponownie. Odpowiedz jedną linią: `<ID> OK relevant=true|false` albo opis problemu.

Po wszystkim uruchom `python -m fpl_advisor ingest` (bez argumentów) - sprawdza komplet. Filmy, które nie przeszły
walidacji po 2 próbach, zostaw (trafią do raportu jako nieprzetworzone).

Potem uruchom `python -m fpl_advisor prepare` jeszcze raz. `prepare` bierze z każdego kanału maksymalnie
`max_videos_per_channel` najnowszych filmów o tej kolejce; jeśli któryś streszczony okazał się nie na temat albo
o wcześniejszej kolejce, w `pending` pojawi się następny z tego kanału - streść go tak samo. Powtarzaj, aż `pending`
będzie puste (maksymalnie 3 rundy streszczeń łącznie).

## 3. Rekomendacja

```bash
python -m fpl_advisor context
```

Przeczytaj `work/advice_instructions.md`, `work/schema_advice.json` i `work/context.md`. Napisz rekomendację jako
JSON zgodny ze schematem do `work/advice.json`. Zasady, które łatwo złamać:
- używaj WYŁĄCZNIE `id` podanych w kontekście; `out_id` musi być z Twojego składu, `in_id` spoza niego,
- sprawdź budżet: bank + cena sprzedaży (`sprzedaż £`) - cena zakupu >= 0, ten sam typ pozycji, maks. 3 z klubu,
- hit (transfery ponad darmowe) kosztuje 4 pkt - proponuj tylko gdy zysk wyraźnie większy,
- konsensus kanałów to sygnał, nie rozstrzygnięcie: zestaw go z formą, `ep_next`, terminarzem i newsami o zdrowiu,
- jeśli filmów jest mało lub kanały się nie zgadzają - napisz to w `disagreements`/`risks`,
- teksty po polsku, konkretnie, z odwołaniem do kanałów i danych.

## 4. Raport i publikacja

```bash
python -m fpl_advisor finish
```

Jeśli wypisze BŁĄD (np. nieznane id) - popraw `work/advice.json` i powtórz. Ostrzeżenia (`!`) dotyczące legalności
transferów traktuj poważnie: popraw rekomendację, jeśli to Twój błąd, i uruchom `finish` ponownie.
Gdy wszystko jest dobrze, opublikuj stronę (zapytaj użytkownika, jeśli nie prosił o publikację):

```bash
python -m fpl_advisor finish --push
```

Na koniec podsumuj użytkownikowi w kilku zdaniach: nagłówek rekomendacji, transfery, kapitan, ostrzeżenia,
brakujące filmy, link do strony (https://wolronick.github.io/myFPLteam/).
