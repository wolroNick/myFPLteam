"""Lista nowych filmów (RSS) i pobieranie transkrypcji z wymiennymi dostawcami.

YouTube blokuje pobieranie napisów z adresów IP centrów danych (np. GitHub Actions).
Rozwiązania, od najprostszego:
  1. uruchom `python -m fpl_advisor fetch` lokalnie (domowe IP) i wypchnij data/transcripts do repo (`git add -f`),
  2. ustaw sekret YT_PROXY_URL (np. proxy rezydencyjne),
  3. ustaw YT_COOKIES_FILE (cookies.txt z zalogowanej przeglądarki) dla yt-dlp.
"""
from __future__ import annotations

import datetime as dt
import glob
import gzip
import json
import os
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
TRANSCRIPTS = Path("data/transcripts")


class TranscriptUnavailable(Exception):
    pass


def latest_videos(channel: dict, since: dt.datetime) -> list[dict]:
    r = requests.get(
        "https://www.youtube.com/feeds/videos.xml",
        params={"channel_id": channel["channel_id"]},
        timeout=30,
    )
    r.raise_for_status()
    out = []
    for e in ET.fromstring(r.content).findall("a:entry", NS):
        published = dt.datetime.fromisoformat(e.find("a:published", NS).text)
        if published < since:
            continue
        if any("/shorts/" in link.get("href", "") for link in e.findall("a:link", NS)):
            continue  # Shorts są za krótkie na analizę i zajmowałyby miejsce w limicie kanału
        vid = e.find("yt:videoId", NS).text
        out.append(
            {
                "id": vid,
                "channel": channel["name"],
                "title": e.find("a:title", NS).text,
                "published": published.isoformat(),
                "url": f"https://www.youtube.com/watch?v={vid}",
            }
        )
    return out


# --- cache transkrypcji ---
def _cache_path(vid: str) -> Path:
    return TRANSCRIPTS / f"{vid}.txt.gz"


def cached_transcript(vid: str) -> str | None:
    p = _cache_path(vid)
    if p.exists():
        return gzip.decompress(p.read_bytes()).decode("utf-8")
    plain = TRANSCRIPTS / f"{vid}.txt"  # ręcznie wrzucone transkrypcje
    return plain.read_text("utf-8") if plain.exists() else None


def _save(vid: str, text: str) -> None:
    TRANSCRIPTS.mkdir(parents=True, exist_ok=True)
    _cache_path(vid).write_bytes(gzip.compress(text.encode("utf-8")))


# --- dostawcy ---
def _via_transcript_api(vid: str, langs: list[str]) -> str:
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api.proxies import GenericProxyConfig

    proxy = os.environ.get("YT_PROXY_URL")
    cfg = GenericProxyConfig(http_url=proxy, https_url=proxy) if proxy else None
    t = YouTubeTranscriptApi(proxy_config=cfg).fetch(vid, languages=langs)
    return " ".join(s.text for s in t)


def _via_ytdlp(vid: str, langs: list[str]) -> str:
    with tempfile.TemporaryDirectory() as d:
        cmd = [
            "yt-dlp", "--skip-download", "--write-subs", "--write-auto-subs",
            "--sub-langs", ",".join(f"{l}.*" for l in langs), "--sub-format", "json3",
            "-o", f"{d}/%(id)s", f"https://www.youtube.com/watch?v={vid}",
        ]
        if os.environ.get("YT_COOKIES_FILE"):
            cmd[1:1] = ["--cookies", os.environ["YT_COOKIES_FILE"]]
        if os.environ.get("YT_PROXY_URL"):
            cmd[1:1] = ["--proxy", os.environ["YT_PROXY_URL"]]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        files = sorted(glob.glob(f"{d}/{vid}*.json3"))
        if not files:
            raise TranscriptUnavailable((res.stderr or res.stdout).strip().splitlines()[-1:] or ["yt-dlp: brak napisów"])
        data = json.loads(Path(files[0]).read_text("utf-8"))
        return " ".join(
            seg.get("utf8", "") for ev in data.get("events", []) for seg in ev.get("segs", [])
        ).replace("\n", " ")


def get_transcript(vid: str, langs: list[str]) -> str:
    """Zwraca transkrypcję z cache albo pobiera ją; rzuca TranscriptUnavailable."""
    if (text := cached_transcript(vid)) is not None:
        return text
    errors = []
    for provider in (_via_transcript_api, _via_ytdlp):
        try:
            text = provider(vid, langs).strip()
            if text:
                _save(vid, text)
                return text
        except Exception as ex:  # noqa: BLE001 - zbieramy powód z każdego dostawcy
            errors.append(f"{provider.__name__}: {type(ex).__name__}: {str(ex)[:120]}")
    raise TranscriptUnavailable("; ".join(errors))
