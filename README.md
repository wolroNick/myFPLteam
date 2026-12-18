# FPL Advisor

Dwa tryby pracy:
- **Lokalny przez Claude Code (domyślny, bez klucza API)** - patrz sekcja poniżej.
- **API w GitHub Actions** - wymaga `ANTHROPIC_API_KEY`; opisany dalej jako „Uruchomienie w GitHub Actions”.

## Tryb lokalny (Claude Code, na Twojej subskrypcji)

Wymagane: Python 3.10+, git, Claude Code. Jednorazowo: `git clone https://github.com/wolroNick/myFPLteam`,
`cd myFPLteam`, `pip install -r requirements.txt`. Przed każdą kolejką:

1. Uruchom Claude Code w katalogu repo i wpisz **`/fpl-report`**.
2. Claude pobierze dane i transkrypcje (z Twojego domowego IP, więc YouTube ich nie blokuje), zleci subagentom
   streszczenie filmów, napisze rekomendację i zbuduje stronę. Na końcu zapyta o publikację (`git push`).

Pod spodem są zwykłe komendy: `prepare` -> `ingest` -> `context` -> `finish [--push]`
(`python -m fpl_advisor <komenda>`), więc możesz je też uruchamiać ręcznie. Pliki pośrednie leżą w `work/` (poza gitem).

---

Automat, który przed każdą kolejką Fantasy Premier League:

1. sprawdza nowe filmy na wybranych kanałach YouTube (RSS, filmy po deadline'ie poprzedniej kolejki, bez Shorts;
   filmy, które po streszczeniu okazują się dotyczyć wcześniejszej kolejki, nie liczą się do konsensusu i są
   wymienione osobno),
2. pobiera transkrypcje,
3. przez Claude wyciąga z każdego filmu konkrety: kto kapitanem, kogo kupić/sprzedać/trzymać, newsy o kontuzjach, chipy,
4. liczy konsensus między kanałami (ilu *różnych* autorów poleca danego zawodnika),
5. łączy to z oficjalnym API FPL (Twój skład, bank, darmowe transfery, chipy, forma, terminarz, kontuzje),
6. generuje rekomendację (transfery, kapitan, chip, co sprawdzić przed deadline'em) i publikuje stronę w `docs/`.

Rekomendacja jest **doradcza** - skrypt niczego nie klika na Twoim koncie. Legalność transferów (budżet, pozycje,
limit 3 z klubu, hit) jest sprawdzana w kodzie niezależnie od modelu; problemy trafiają do sekcji „Do sprawdzenia”.

## Dane i „baza”

Nie ma osobnej bazy. Stan żyje w repo jako JSON: `data/videos/*.json` (wyniki ekstrakcji, żeby nie płacić dwa razy
za ten sam film), `data/reports/gw*.json` (raporty), `data/transcripts/*.txt.gz` (cache transkrypcji - tylko lokalnie,
wyłączony z gita w `.gitignore`, więc `finish --push` go nie publikuje). Strona to czysty
HTML w `docs/`. Arkusz Google nie jest potrzebny; można go dodać później jako eksport, jeśli chcesz.

## Tryb API: uruchomienie w GitHub Actions (opcjonalnie)

1. W *Settings → Secrets and variables → Actions* dodaj `ANTHROPIC_API_KEY`.
2. W *Settings → Pages* ustaw źródło: branch domyślny, folder `/docs`.
3. Workflow `fpl-report.yml` domyślnie uruchamia się ręcznie; odkomentuj w nim `schedule`, by działał co 6 h. Jeśli do deadline'u jest więcej niż `run_window_hours` (60 h) albo nic się
   nie zmieniło (nowe filmy, skład, newsy), kończy się bez kosztów. Ręcznie: *Actions → FPL report → Run workflow*.
   Uwaga: harmonogramy (`schedule`) GitHub uruchamia tylko z domyślnego brancha.

Lokalnie: `pip install -r requirements.txt`, `export ANTHROPIC_API_KEY=...`, `python -m fpl_advisor run --force`.

## Ważne: YouTube blokuje transkrypcje z serwerów

YouTube odrzuca pobieranie napisów z adresów IP centrów danych („Sign in to confirm you're not a bot”), więc na
runnerach GitHub Actions to prawdopodobnie nie zadziała. Opcje:

- **Najprościej:** uruchom lokalnie `python -m fpl_advisor fetch` (domowe IP), a potem
  `git add -f data/transcripts`, `git commit` i `git push`. Actions użyje transkrypcji z cache i zrobi resztę.
  Możesz też wrzucić ręcznie plik `data/transcripts/<id_filmu>.txt`. Uwaga: w publicznym repo wypchnięte
  transkrypcje (cudze treści) będą widoczne dla wszystkich.
- Sekret `YT_PROXY_URL` (proxy rezydencyjne) - używany przez oba mechanizmy pobierania.
- Zmienna `YT_COOKIES_FILE` - cookies.txt z zalogowanej przeglądarki dla `yt-dlp`.

Filmy bez transkrypcji są wymienione w raporcie w sekcji „Nieprzetworzone filmy”.

## Konfiguracja (`config.json`)

- `entry_id` - ID Twojej drużyny, `channels` - lista kanałów (feed RSS po `channel_id`),
- `max_videos_per_channel` - ile najnowszych filmów o danej kolejce brać z jednego kanału (domyślnie 2). Filmy
  z samą starszą kolejką w tytule są pomijane od razu; nie na temat, o starszej kolejce lub bez transkrypcji nie
  zajmują miejsca w limicie (w trybie lokalnym zastępstwo pojawia się po ponownym `prepare`),
- `free_transfers` - `null` = szacowane z historii (+1 na kolejkę, maks. 5, chipy WC/FH nie zużywają); podaj liczbę, żeby nadpisać,
- `extract_model`, `advice_model` - modele Claude (ekstrakcja na tańszym modelu zmniejszy koszt),
- `run_window_hours`, `max_transcript_chars`, `transcript_langs`.

## Testy

`python tests/smoke.py` - cały pipeline na prawdziwych danych FPL i RSS, z atrapą Claude i transkrypcji.
`python tests/test_selection.py` - offline: wybór filmów (limit na kanał, kolejka, pomijanie Shorts).
