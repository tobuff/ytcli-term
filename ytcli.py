#!/usr/bin/env python3
"""ytcli – ein minimales YouTube-Frontend fürs Terminal.

Start:  python3 ytcli.py   (oder: uv run ytcli.py)

Suchbegriff eintippen und Enter drücken. In der Trefferliste mit den
Pfeiltasten auswählen: Enter spielt das Video (max. 1080p), Shift+Enter
(bzw. Ctrl+Enter) spielt nur das Audio in bester Qualität, Ctrl+A lädt nur
die Audiospur und Ctrl+V das Video des markierten Eintrags in das
Verzeichnis, aus dem ytcli gestartet wurde. In der Eingabe bewegen ←/→
den Cursor, Pos1/Ende springen an den Anfang/das Ende. Befehle werden erst
mit Enter ausgeführt: "h" öffnet den Verlauf, "q" oder "e" beendet das
Programm (Ctrl+C geht auch). Im Verlauf führt Esc zurück zur Suche.

Abgespielte Videos landen in history.json – neben diesem Skript, wenn dort
schon eine liegt, sonst unter ~/.local/share/ytcli – und werden in der
Tabelle grün dargestellt.

Während der Wiedergabe meldet sich mpv per MPRIS an, sodass playerctl und
die Waybar den Titel anzeigen und pausieren können (dafür wird das Paket
mpv-mpris systemweit benötigt). Strg+Y kopiert den Link des markierten
Eintrags in die Zwischenablage. Bricht mpv mit einem Fehler ab, fragt ytcli
nach, ob es mit yt-dlp versuchen soll (Enter = ja, Esc = abbrechen).

Voraussetzungen: mpv und yt-dlp (eine Installation im venv des Projekts wird
bevorzugt), für die MPRIS-Steuerung zusätzlich mpv-mpris. Fehlt etwas, sagt
ytcli das beim Start.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from io import StringIO
from pathlib import Path

try:
    import termios
    import tty
except ImportError:  # Windows kennt die termios-API nicht
    sys.exit("ytcli benötigt ein Unix-Terminal (Linux/macOS).")

try:
    from rich.cells import cell_len
    from rich.console import Console
    from rich.text import Text
except ImportError as error:  # fehlende Abhängigkeit verständlich melden
    sys.exit(
        f"ytcli benötigt das Paket „rich“ ({error}).\n"
        "Installiere die Abhängigkeiten z. B. mit:  uv sync"
    )

SEARCH_URL = "https://www.youtube.com/results"
RESULT_COUNT = 20  # so viele Treffer zeigt die Liste
SEARCH_LIMIT = 25  # etwas mehr abfragen, damit auch wirklich 20 zusammenkommen
PLAYLIST_FILTER = "EgIQAw%3D%3D"  # YouTube-Suchfilter „nur Playlists“
INNERTUBE_URL = "https://www.youtube.com/youtubei/v1/search"
_INNERTUBE_API_KEY = re.compile(r'"INNERTUBE_API_KEY":"([^"]+)"')
_INNERTUBE_VERSION = re.compile(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)"')
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)


# Manche Netze haben kein funktionierendes IPv6. YouTube liefert dann viele
# nicht erreichbare IPv6-Adressen vor den IPv4-Adressen, und urllib wartet pro
# Adresse bis zum Timeout – die Suche wirkt minutenlang wie eingefroren.
# Deshalb IPv6-Adressen nach hinten sortieren, damit IPv4 zuerst drankommt.
_getaddrinfo = socket.getaddrinfo


def _ipv4_first(host, port, family=0, type=0, proto=0, flags=0):
    infos = _getaddrinfo(host, port, family, type, proto, flags)
    if family != socket.AF_UNSPEC:
        return infos
    ipv4 = [info for info in infos if info[0] == socket.AF_INET]
    ipv6 = [info for info in infos if info[0] == socket.AF_INET6]
    return ipv4 + ipv6


socket.getaddrinfo = _ipv4_first


# --------------------------------------------------------------------------
# Datenmodell
# --------------------------------------------------------------------------


@dataclass
class Video:
    video_id: str
    title: str
    duration: str
    views: str
    channel: str
    date: str
    kind: str = "video"  # "video" oder "playlist"
    items: str = ""  # Anzahl der Einträge einer Playlist

    @property
    def url(self) -> str:
        if self.kind == "playlist":
            return f"https://www.youtube.com/playlist?list={self.video_id}"
        return f"https://www.youtube.com/watch?v={self.video_id}"


# --------------------------------------------------------------------------
# Verlauf
# --------------------------------------------------------------------------

def _history_path() -> str:
    """Ort der Verlaufsdatei bestimmen.

    Eine bereits vorhandene Datei neben dem Skript gewinnt, damit bestehende
    Verläufe erhalten bleiben. Sonst liegt sie unter ~/.local/share/ytcli –
    dort darf auch dann geschrieben werden, wenn der Programmordner
    schreibgeschützt ist (z. B. nach einer Installation aus PyPI).
    """
    local = Path(__file__).resolve().with_name("history.json")
    if local.exists():
        return str(local)
    return str(Path.home() / ".local" / "share" / "ytcli" / "history.json")


class History:
    """Chronologisches Protokoll aller abgespielten Videos (history.json)."""

    def __init__(self, path: str | None = None) -> None:
        self.path = path or _history_path()
        self.entries: list[dict] = []
        self.played: set[str] = set()
        self.writable = True  # False, wenn der Verlauf nicht gespeichert werden kann
        self._load()
        if not os.path.exists(self.path):
            self._save()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            data = data.get("videos")
        if not isinstance(data, list):
            return
        for entry in data:
            if isinstance(entry, dict) and isinstance(entry.get("video_id"), str):
                self.entries.append(entry)
                self.played.add(entry["video_id"])

    def record(self, video: Video, mode: str) -> None:
        self.entries.append(
            {
                "played_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "video_id": video.video_id,
                "title": video.title,
                "channel": video.channel,
                "duration": video.duration,
                "views": video.views,
                "date": video.date,
                "url": video.url,
                "mode": mode,
                "kind": video.kind,
                "items": video.items,
            }
        )
        self.played.add(video.video_id)
        self._save()

    def _save(self) -> None:
        target = Path(self.path)
        temp_path = target.with_name(target.name + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(self.entries, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(temp_path, target)
        except OSError:
            # Ein nicht schreibbares Log darf die Wiedergabe nicht verhindern.
            self.writable = False
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            return
        self.writable = True


HISTORY_PAGE = 20


@dataclass
class State:
    query: str = ""
    cursor: int = 0  # Position im buffer (0 = vor dem ersten Zeichen)
    videos: list[Video] = field(default_factory=list)
    selected: int = 0
    scroll: int = 0
    buffer: str = ""
    status: str = ""
    status_style: str = "dim"
    played: set[str] = field(default_factory=set)
    mode: str = "search"  # "search" oder "history"
    playlists: bool = False  # letzte Suche war eine Playlist-Suche
    error_message: str = ""  # Meldung, die unter dem Prompt angezeigt wird
    history_videos: list[Video] = field(default_factory=list)
    history_selected: int = 0
    history_scroll: int = 0

    @property
    def active_videos(self) -> list[Video]:
        return self.history_videos if self.mode == "history" else self.videos

    @property
    def active_selected(self) -> int:
        return self.history_selected if self.mode == "history" else self.selected


# --------------------------------------------------------------------------
# Suche
# --------------------------------------------------------------------------


def _text(node: object) -> str:
    """Text aus einem YouTube-Textobjekt (simpleText oder runs) holen."""
    if not isinstance(node, dict):
        return ""
    if isinstance(node.get("simpleText"), str):
        return node["simpleText"]
    runs = node.get("runs")
    if isinstance(runs, list):
        return "".join(r.get("text", "") for r in runs if isinstance(r, dict))
    return ""


def _initial_data(html: str) -> dict:
    marker = html.find("ytInitialData")
    if marker < 0:
        raise ValueError("ytInitialData nicht gefunden")
    start = html.find("{", marker)
    if start < 0:
        raise ValueError("ytInitialData ist kein JSON-Objekt")
    data, _ = json.JSONDecoder().raw_decode(html[start:])
    return data


def _walk_dicts(obj: object):
    """Alle Dicts eines JSON-Baums in Dokumentreihenfolge liefern (preorder)."""
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk_dicts(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _walk_dicts(value)


def _walk_video_renderers(obj: object):
    for node in _walk_dicts(obj):
        renderer = node.get("videoRenderer")
        if isinstance(renderer, dict):
            yield renderer


def _walk_lockups(obj: object):
    for node in _walk_dicts(obj):
        lockup = node.get("lockupViewModel")
        if isinstance(lockup, dict):
            yield lockup


def _find_continuations(obj: object) -> list[str]:
    """Alle Fortsetzungs-Token der Suche in Dokumentreihenfolge einsammeln."""
    tokens: list[str] = []
    for node in _walk_dicts(obj):
        command = node.get("continuationCommand")
        if isinstance(command, dict) and isinstance(command.get("token"), str):
            tokens.append(command["token"])
    return tokens


def _metadata_rows(obj: object) -> list[list[str]]:
    """Die Textzeilen (metadataParts) eines lockupViewModel einsammeln."""
    rows: list[list[str]] = []
    for node in _walk_dicts(obj):
        parts = node.get("metadataParts")
        if not isinstance(parts, list):
            continue
        row = [
            text["content"]
            for part in parts
            if isinstance(part, dict)
            for text in [part.get("text")]
            if isinstance(text, dict) and isinstance(text.get("content"), str)
        ]
        if row:
            rows.append(row)
    return rows


def _badge_texts(obj: object) -> list[str]:
    """Texte der Thumbnail-Badges (z.B. „198 videos“) einsammeln."""
    texts: list[str] = []
    for node in _walk_dicts(obj):
        badge = node.get("thumbnailBadgeViewModel")
        if isinstance(badge, dict) and isinstance(badge.get("text"), str):
            texts.append(badge["text"])
    return texts


def _playlist_from_lockup(lockup: dict) -> Video | None:
    """Playlist-Treffer (neues lockupViewModel) in ein Video umwandeln."""
    content_type = lockup.get("contentType")
    if (
        isinstance(content_type, str)
        and content_type != "LOCKUP_CONTENT_TYPE_PLAYLIST"
    ):
        return None
    playlist_id = lockup.get("contentId")
    if not isinstance(playlist_id, str) or not playlist_id:
        return None

    metadata = lockup.get("metadata") or {}
    title_node = (metadata.get("lockupMetadataViewModel") or {}).get("title") or {}
    title = title_node.get("content")
    if not isinstance(title, str) or not title:
        title = "(ohne Titel)"

    channel = "–"
    date = "–"
    for row in _metadata_rows(metadata):
        for part in row:
            if part in ("Playlist", "Mix", "Album"):
                continue
            if part.startswith("Updated "):
                date = part[len("Updated ") :]
                continue
            if channel == "–" and part and "·" not in part:
                channel = part

    items = "–"
    for badge in _badge_texts(lockup):
        match = re.match(r"([\d.,]+\s*[KMB]?)", badge)
        if match:
            items = match.group(1).replace(" ", "")
            break

    return Video(
        video_id=playlist_id,
        title=title,
        duration="–",
        views="–",
        channel=channel,
        date=date,
        kind="playlist",
        items=items,
    )


def _collect_items(
    obj: object, videos: list[Video], seen: set[str], limit: int, playlists: bool
) -> None:
    """Neue Treffer aus einer Antwort anhängen, bis `limit` erreicht ist."""
    renderers = _walk_lockups(obj) if playlists else _walk_video_renderers(obj)
    for renderer in renderers:
        video = _playlist_from_lockup(renderer) if playlists else _video_from_renderer(renderer)
        if video is None or video.video_id in seen:
            continue
        seen.add(video.video_id)
        videos.append(video)
        if len(videos) >= limit:
            return


def _continuation_page(token: str, api_key: str, client_version: str) -> dict:
    """Weitere Ergebnisseite über die Innertube-API der Suche nachladen."""
    body = json.dumps(
        {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": client_version,
                    "hl": "en",
                    "gl": "US",
                }
            },
            "continuation": token,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{INNERTUBE_URL}?key={api_key}&prettyPrint=false",
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _compact_number(number: int) -> str:
    """Views kompakt und auf ganze Zahlen gerundet: 59.2M -> 59M."""
    if number < 1_000:
        return str(number)
    # Kleinste Einheit, in der der gerundete Wert unter 1000 bleibt.
    for unit, factor in (("K", 1_000), ("M", 1_000_000), ("B", 1_000_000_000)):
        rounded = round(number / factor)
        if rounded < 1_000 or unit == "B":
            return f"{rounded}{unit}"
    return str(number)


def _is_live(renderer: dict) -> bool:
    for badge in renderer.get("badges") or []:
        meta = badge.get("metadataBadgeRenderer") or {}
        if "LIVE" in str(meta.get("style", "")).upper():
            return True
        if "live" in _text(meta.get("label") or {}).lower():
            return True
    return "watching" in _text(renderer.get("viewCountText")).lower()


def _video_from_renderer(renderer: dict) -> Video | None:
    video_id = renderer.get("videoId")
    if not isinstance(video_id, str) or not video_id:
        return None
    title = _text(renderer.get("title")) or "(ohne Titel)"
    live = _is_live(renderer)
    views_text = _text(renderer.get("viewCountText"))
    digits = re.sub(r"\D", "", views_text)
    if live:
        duration = "LIVE"
        views = "live"
    else:
        duration = _text(renderer.get("lengthText")) or "–"
        views = _compact_number(int(digits)) if digits else "–"
    channel = (
        _text(renderer.get("ownerText"))
        or _text(renderer.get("longBylineText"))
        or _text(renderer.get("shortBylineText"))
        or "–"
    )
    date = _text(renderer.get("publishedTimeText")) or "–"
    return Video(video_id, title, duration, views, channel, date)


def _search(query: str, limit: int, playlists: bool) -> list[Video]:
    """YouTube-Suche über die Ergebnisseite (eine Anfrage, alle Spalten).

    Die erste Seite liefert nur etwa 19–20 Treffer. Reichen sie nicht für
    `limit`, werden bis zu drei weitere Seiten nachgeladen.
    """
    params = {"search_query": query, "hl": "en", "gl": "US", "persist_hl": "1"}
    if playlists:
        params["sp"] = PLAYLIST_FILTER
    request = urllib.request.Request(
        f"{SEARCH_URL}?{urllib.parse.urlencode(params)}",
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        html = response.read().decode("utf-8", "replace")
    data = _initial_data(html)
    videos: list[Video] = []
    seen: set[str] = set()
    _collect_items(data, videos, seen, limit, playlists)

    if len(videos) < limit:
        api_key = _INNERTUBE_API_KEY.search(html)
        version = _INNERTUBE_VERSION.search(html)
        client_version = version.group(1) if version else "2.20240101.00.00"
        queue = _find_continuations(data)
        tried: set[str] = set()
        for _ in range(3):
            token = next((item for item in queue if item not in tried), None)
            if token is None or len(videos) >= limit:
                break
            tried.add(token)
            if api_key is None:
                break
            try:
                page = _continuation_page(token, api_key.group(1), client_version)
            except (OSError, ValueError):
                break
            _collect_items(page, videos, seen, limit, playlists)
            queue.extend(
                item for item in _find_continuations(page) if item not in tried
            )

    if not videos:
        raise RuntimeError("keine Treffer in der Antwort gefunden")
    return videos[:limit]


def search_youtube(query: str, limit: int = SEARCH_LIMIT) -> list[Video]:
    """Suche nach Videos über die YouTube-Ergebnisseite."""
    return _search(query, limit, playlists=False)


def search_playlists(query: str, limit: int = SEARCH_LIMIT) -> list[Video]:
    """Suche nur nach Playlists (YouTube-Suchfilter „Playlist“)."""
    return _search(query, limit, playlists=True)


def search_ytdlp(query: str, limit: int = SEARCH_LIMIT) -> list[Video]:
    """Fallback-Suche über yt-dlp (ohne Datum, da die Suche es nicht liefert)."""
    from yt_dlp import YoutubeDL

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"ytsearch{limit}:{query}", download=False)
    videos: list[Video] = []
    for entry in (info or {}).get("entries") or []:
        video_id = entry.get("id")
        if not video_id:
            continue
        duration = entry.get("duration")
        views = entry.get("view_count")
        videos.append(
            Video(
                video_id=video_id,
                title=entry.get("title") or "(ohne Titel)",
                duration=_format_seconds(duration) if duration else "–",
                views=_compact_number(views) if views else "–",
                channel=entry.get("channel") or entry.get("uploader") or "–",
                date="–",
            )
        )
    if not videos:
        raise RuntimeError("keine Treffer")
    return videos


def _format_seconds(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _search_failed(state: State, message: str) -> None:
    """Fehlgeschlagene Suche melden und die Eingabe zur Korrektur leeren."""
    state.status = message
    state.status_style = "red"
    state.buffer = ""
    state.cursor = 0


def run_search(state: State, playlists: bool = False) -> None:
    """Suche starten; mit `playlists` nur Playlists (Eingabe „p <Text>“)."""
    state.error_message = ""
    text = state.buffer.strip()
    query = text
    if playlists:
        # Das Präfix „p “ gehört nicht zur Suche.
        query = text[2:].strip() if text[:2].lower() == "p " else text
        if text.lower() == "p":
            query = ""
    if not query:
        state.status = "Bitte Suchbegriff nach „p “ eingeben"
        state.status_style = "yellow"
        return
    label = "Playlists" if playlists else "Treffer"
    state.playlists = playlists
    state.status = (
        f"Suche nach Playlists zu „{query}“ …"
        if playlists
        else f"Suche nach „{query}“ …"
    )
    state.status_style = "dim"
    draw(*build_screen(state))
    try:
        videos = (
            search_playlists(query) if playlists else search_youtube(query)
        )[:RESULT_COUNT]
    except Exception as first_error:  # noqa: BLE001 - Netz/Parse-Fehler abfangen
        if playlists:
            # yt-dlp kann nicht nach Playlists filtern -> kein Fallback.
            _search_failed(state, f"Playlist-Suche fehlgeschlagen: {first_error}")
            return
        try:
            videos = search_ytdlp(query)[:RESULT_COUNT]
        except Exception as second_error:  # noqa: BLE001
            _search_failed(state, f"Suche fehlgeschlagen: {second_error}")
            return
        state.status = f"{len(videos)} Treffer (yt-dlp-Fallback: {first_error})"
        state.status_style = "yellow"
    else:
        if playlists and len(videos) == 1:
            label = "Playlist"
        state.status = f"{len(videos)} {label} für „{query}“"
        state.status_style = "dim"
    state.query = query
    state.videos = videos
    state.selected = 0
    state.scroll = 0
    state.buffer = ""
    state.cursor = 0
    state.mode = "search"


def open_history(state: State, history: History) -> None:
    """Verlauf aus history.json laden und anzeigen (neueste zuerst)."""
    videos: list[Video] = []
    for entry in reversed(history.entries):
        video_id = entry.get("video_id")
        if not isinstance(video_id, str) or not video_id:
            continue
        videos.append(
            Video(
                video_id=video_id,
                title=entry.get("title") or "(ohne Titel)",
                duration=entry.get("duration") or "–",
                views=entry.get("views") or "–",
                channel=entry.get("channel") or "–",
                date=entry.get("date") or "–",
                kind=entry.get("kind") or "video",
                items=entry.get("items") or "",
            )
        )
    state.history_videos = videos
    state.history_selected = 0
    state.history_scroll = 0
    state.mode = "history"
    if videos:
        state.status = f"Verlauf: {len(videos)} Wiedergabe(n)"
        state.status_style = "dim"
    else:
        state.status = "Verlauf ist noch leer"
        state.status_style = "dim"


# --------------------------------------------------------------------------
# Wiedergabe
# --------------------------------------------------------------------------


# Video höchstens 1080p, Audio immer der beste verfügbare Stream.
VIDEO_FORMAT = "bv*[height<=1080]+ba/b[height<=1080]/b"
# Zum Herunterladen eine fertige Datei wählen, damit kein ffmpeg nötig ist.
VIDEO_DOWNLOAD_FORMAT = "b[height<=1080]/b"
AUDIO_FORMAT = "ba/b"
MPRIS_SO = Path(__file__).resolve().with_name("mpv-mpris.so")


def _mpris_script() -> str | None:
    """Pfad zum MPRIS-Plugin (mpv-mpris) oder None, wenn mpv es selbst lädt."""
    # Diese Pfade lädt mpv von allein; ein zusätzliches --script würde den
    # Player doppelt anmelden.
    auto_loaded = (
        Path.home() / ".config/mpv/scripts/mpris.so",
        Path("/etc/mpv/scripts/mpris.so"),
    )
    if any(path.exists() for path in auto_loaded):
        return None
    for candidate in (MPRIS_SO, Path("/usr/lib/mpv-mpris/mpris.so")):
        if candidate.exists():
            return str(candidate)
    return None


def _mpris_args(video: Video) -> list[str]:
    """MPRIS-Metadaten und Plugin, damit playerctl/waybar steuern können."""
    args = [f"--force-media-title={video.title}"]
    script = _mpris_script()
    if script:
        args.append(f"--script={script}")
    return args


def _project_ytdlp() -> Path | None:
    """Das yt-dlp aus dem Projekt-venv, sofern vorhanden.

    Es ist an pyproject.toml gebunden und damit meist neuer als ein systemweit
    installiertes; ältere Versionen können manche Videos nicht mehr auflösen.
    """
    candidate = Path(__file__).resolve().parent / ".venv" / "bin" / "yt-dlp"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def _ytdlp_path() -> str | None:
    """Ausführbare yt-dlp-Datei – auch für mpvs ytdl_hook (--script-opts)."""
    project = _project_ytdlp()
    if project:
        return str(project)
    return shutil.which("yt-dlp")


def _ytdlp_command() -> list[str] | None:
    """yt-dlp als Kommandozeile (Binary bevorzugt, sonst als Python-Modul)."""
    binary = _ytdlp_path()
    if binary:
        return [binary]
    if importlib.util.find_spec("yt_dlp") is None:
        return None
    return [sys.executable, "-m", "yt_dlp"]


_ERROR_HINT = re.compile(
    r"(?i)\b(error|failed|failure|unable|cannot|invalid|forbidden|unavailable|denied)\b"
)


def _stderr_summary(text: str) -> str:
    """Eine knappe, aussagekräftige Fehlerzeile aus der Ausgabe ziehen."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    for line in reversed(lines):
        if _ERROR_HINT.search(line):
            return line
    return lines[-1]


def _drain_stream(stream: object, sink: list[str]) -> None:
    """Ausgabe im Hintergrund mitlesen, damit die Pipe nicht vollläuft."""
    if stream is None:
        return
    try:
        for line in stream:  # type: ignore[union-attr]
            sink.append(line)
    except (OSError, ValueError):
        pass


def _mpv_log_path() -> str:
    """Frische Logdatei für einen mpv-Lauf (wird danach wieder gelöscht)."""
    handle, path = tempfile.mkstemp(prefix="ytcli-mpv-", suffix=".log")
    os.close(handle)
    return path


def _remove_quietly(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _run_visible(command: list[str], stdin: object = None) -> int:
    """Prozess im Vordergrund laufen lassen, ohne die Ausgabe umzuleiten.

    mpv zeichnet Fortschrittsbalken und Statuszeile nur an Ort und Stelle,
    solange stdout das Terminal ist. Hängt stdout an einer Pipe, schreibt mpv
    jede Aktualisierung in eine neue Zeile und der Bildschirm scrollt endlos.
    Die Fehlermeldungen holt ytcli deshalb aus mpvs --log-file.
    """
    process = subprocess.Popen(command, stdin=stdin)
    try:
        return process.wait()
    except KeyboardInterrupt:
        process.kill()
        raise


_MPV_LOG_LINE = re.compile(
    r"^\[\s*[\d.]+\]\[(?P<level>[a-zA-Z]+)\]\[[^\]]+\]\s*(?P<message>.*)$"
)


def _mpv_error_from_log(path: str) -> str:
    """Fehlerzeilen (Level error/fatal) aus mpvs Logdatei ziehen.

    Mehrere Zeilen werden mit Zeilenumbruch zurückgegeben; die Statuszeile
    nutzt davon nur die erste.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return ""
    messages: list[str] = []
    for line in lines:
        match = _MPV_LOG_LINE.match(line)
        if not match or match.group("level") not in ("e", "f"):
            continue
        message = match.group("message").strip()
        if not message or message in messages:
            continue
        messages.append(message[:200])
    return "\n".join(messages[:4])


def _mpv_base(video: Video) -> list[str] | None:
    """mpv-Aufruf mit Fortschrittsleiste und MPRIS-Metadaten (ohne Quelle)."""
    mpv = shutil.which("mpv")
    if not mpv:
        return None
    # mpv 0.42 stellt jedes yt-dlp-Format als eigene Edition/Spur bereit und
    # gibt beim Start die ganze Liste aus. Nur das gewählte Format nutzen;
    # Fortschrittsleiste, Titel und Tags erscheinen weiterhin.
    return [
        mpv,
        "--term-osd-bar",
        "--script-opts-append=ytdl_hook-all_formats=no",
        "--script-opts-append=ytdl_hook-force_all_formats=no",
        *_mpris_args(video),
    ]


def _play_direct(video: Video, audio_only: bool) -> tuple[bool, str]:
    """Erster Versuch: mpv bekommt direkt den YouTube-Link."""
    base = _mpv_base(video)
    if base is None:
        return False, "mpv nicht gefunden"
    log_path = _mpv_log_path()
    # mpv-Ausgabe (Fortschrittsleiste, Statuszeile) im Terminal anzeigen.
    command = [*base, f"--log-file={log_path}"]
    if audio_only:
        command += ["--no-video", f"--ytdl-format={AUDIO_FORMAT}"]
    else:
        command.append(f"--ytdl-format={VIDEO_FORMAT}")
    # mpv lädt sonst das yt-dlp aus dem PATH, das vom Projekt abweichen kann.
    ytdlp = _ytdlp_path()
    if ytdlp:
        command.append(f"--script-opts-append=ytdl_hook-ytdl_path={ytdlp}")
    command += ["--", video.url]
    try:
        returncode = _run_visible(command)
    except OSError as error:
        _remove_quietly(log_path)
        return False, f"mpv konnte nicht gestartet werden: {error}"
    except KeyboardInterrupt:
        _remove_quietly(log_path)
        return True, ""
    # 0 = normal beendet, <0 = durch Signal beendet (z.B. Strg+C) -> kein Fallback
    if returncode <= 0:
        _remove_quietly(log_path)
        return True, ""
    detail = _mpv_error_from_log(log_path)
    _remove_quietly(log_path)
    return False, detail or f"mpv endete mit Code {returncode}"


def _play_via_ytdlp(video: Video, audio_only: bool) -> tuple[bool, str]:
    """Fallback: yt-dlp lädt und reicht den Stream per Pipe an mpv weiter."""
    base = _mpv_base(video)
    ytdlp = _ytdlp_command()
    if base is None or ytdlp is None:
        return False, "mpv oder yt-dlp nicht gefunden"
    video_format = AUDIO_FORMAT if audio_only else VIDEO_FORMAT
    downloader = ytdlp + [
        "--no-warnings",
        "--no-playlist",
        "-f",
        video_format,
        "-o",
        "-",
        "--",
        video.url,
    ]
    log_path = _mpv_log_path()
    player = [*base, "--no-ytdl", f"--log-file={log_path}"]
    if audio_only:
        player.append("--no-video")
    player += ["--", "-"]
    try:
        downloader_process = subprocess.Popen(
            downloader,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError as error:
        _remove_quietly(log_path)
        return False, f"yt-dlp konnte nicht gestartet werden: {error}"
    downloader_errors: list[str] = []
    downloader_thread = threading.Thread(
        target=_drain_stream,
        args=(downloader_process.stderr, downloader_errors),
        daemon=True,
    )
    downloader_thread.start()
    try:
        try:
            returncode = _run_visible(player, stdin=downloader_process.stdout)
        finally:
            if downloader_process.stdout:
                downloader_process.stdout.close()
            if downloader_process.poll() is None:
                downloader_process.terminate()
            downloader_thread.join(timeout=1)
    except OSError as error:
        downloader_process.kill()
        _remove_quietly(log_path)
        return False, f"mpv konnte nicht gestartet werden: {error}"
    except KeyboardInterrupt:
        downloader_process.terminate()
        _remove_quietly(log_path)
        return False, "Wiedergabe abgebrochen"
    if returncode == 0:
        _remove_quietly(log_path)
        return True, ""
    # Die Fehlermeldung des Downloaders ist meist die aussagekräftigere.
    detail = _stderr_summary("".join(downloader_errors)) or _mpv_error_from_log(
        log_path
    )
    _remove_quietly(log_path)
    return False, detail or "Wiedergabe abgebrochen"


def play(terminal: "Terminal", state: State, history: History, audio_only: bool) -> None:
    videos = state.active_videos
    if not videos:
        return
    video = videos[min(state.active_selected, len(videos) - 1)]
    label = "♪ Audio" if audio_only else "▶ Video"
    history.record(video, "audio" if audio_only else "video")
    state.error_message = ""
    state.status = f"{label}: {video.title} läuft …"
    state.status_style = "green"
    terminal.leave_raw()
    # Tabelle sichtbar lassen (kein Bildschirm löschen); mpv bekommt den Bereich
    # unter der Leerzeile nach dem Prompt.
    draw(*build_screen(state))
    _, _, reserve = _layout(_term_size()[1])
    # Eine Zeile bleibt als Abstand unter dem Prompt frei; mpv beginnt danach.
    offset = 2 if reserve >= 3 else min(1, reserve)
    if offset:
        _write("\r\n" * offset)
    try:
        played, error = _play_direct(video, audio_only)
        if played:
            state.status = f"{label} beendet: {video.title}"
            state.status_style = "green"
        elif _ask_fallback(terminal, state, error):
            terminal.leave_raw()
            state.error_message = ""
            state.status = "Versuche Wiedergabe über yt-dlp …"
            state.status_style = "yellow"
            draw(*build_screen(state))
            played, fallback_error = _play_via_ytdlp(video, audio_only)
            if played:
                state.status = f"{label} beendet: {video.title}"
                state.status_style = "green"
            else:
                detail = fallback_error or error or "unbekannter Fehler"
                first_line = detail.splitlines()[0] if detail.splitlines() else detail
                state.status = f"Wiedergabe fehlgeschlagen: {first_line}"
                state.status_style = "red"
                state.error_message = detail
        else:
            state.status = f"{label} abgebrochen (mpv-Fehler)"
            state.status_style = "yellow"
            state.error_message = error or "mpv meldete einen Fehler"
    finally:
        terminal.enter_raw()


def _ask_fallback(terminal: "Terminal", state: State, error: str) -> bool:
    """Nach einem mpv-Fehler fragen, ob yt-dlp versucht werden soll.

    Enter = ja, Esc = abbrechen. Die Fehlermeldung bleibt dabei unter dem
    Prompt stehen, damit sie vor dem nächsten Neuzeichnen gelesen werden kann.
    """
    terminal.enter_raw()
    # Tasten, die noch während mpv gedrückt wurden, dürfen die Abfrage nicht
    # beantworten, bevor die Meldung überhaupt zu sehen ist.
    try:
        termios.tcflush(0, termios.TCIFLUSH)
    except termios.error:
        pass
    state.error_message = error or "mpv meldete einen Fehler"
    state.status = "mpv-Fehler – mit yt-dlp versuchen? Enter = ja, Esc = abbrechen"
    state.status_style = "red"
    while True:
        draw(*build_screen(state))
        name, _ = read_key()
        if name == "resize":
            continue
        if name == "enter":
            return True
        if name in ("esc", "quit"):
            return False


def download_media(
    terminal: "Terminal", state: State, start_dir: Path, audio_only: bool
) -> None:
    """Audio- oder Videospur des markierten Eintrags ins Startverzeichnis laden."""
    videos = state.active_videos
    if not videos:
        return
    video = videos[min(state.active_selected, len(videos) - 1)]
    if video.kind == "playlist":
        state.status = "Playlists lassen sich nicht als einzelne Datei laden"
        state.status_style = "yellow"
        return
    ytdlp = _ytdlp_command()
    if ytdlp is None:
        state.status = "yt-dlp nicht gefunden"
        state.status_style = "red"
        return
    label = "Audio" if audio_only else "Video"
    fmt = AUDIO_FORMAT if audio_only else VIDEO_DOWNLOAD_FORMAT
    state.error_message = ""
    state.status = f"⬇ {label}: {video.title} → {start_dir}"
    state.status_style = "green"
    terminal.leave_raw()
    draw(*build_screen(state))
    _, _, reserve = _layout(_term_size()[1])
    offset = 2 if reserve >= 3 else min(1, reserve)
    if offset:
        _write("\r\n" * offset)
    command = ytdlp + [
        "--no-warnings",
        "--no-playlist",
        "-f",
        fmt,
        "--",
        video.url,
    ]
    errors: list[str] = []
    try:
        try:
            process = subprocess.Popen(
                command,
                cwd=str(start_dir),
                stderr=subprocess.PIPE,
                text=True,
            )
        except OSError as error:
            state.status = f"yt-dlp konnte nicht gestartet werden: {error}"
            state.status_style = "red"
            return
        reader = threading.Thread(
            target=_drain_stream, args=(process.stderr, errors), daemon=True
        )
        reader.start()
        try:
            returncode = process.wait()
        except KeyboardInterrupt:
            process.terminate()
            process.wait()
            returncode = -1
        finally:
            reader.join(timeout=1)
        if returncode == 0:
            state.status = f"{label} geladen: {video.title} → {start_dir}"
            state.status_style = "green"
        else:
            detail = _stderr_summary("".join(errors)) or (
                f"yt-dlp endete mit Code {returncode}"
            )
            first_line = detail.splitlines()[0] if detail.splitlines() else detail
            state.status = f"Download fehlgeschlagen: {first_line}"
            state.status_style = "red"
            state.error_message = detail
    finally:
        terminal.enter_raw()


def copy_link(text: str) -> str | None:
    """Link in die Zwischenablage kopieren; None bei Erfolg, sonst Fehlertext."""
    last_error = ""
    for command in (
        ["wl-copy"],
        ["xclip", "-selection", "clipboard"],
        ["xsel", "--clipboard", "--input"],
    ):
        if not shutil.which(command[0]):
            continue
        try:
            subprocess.run(command, input=text, text=True, check=True)
            return None
        except (OSError, subprocess.CalledProcessError) as error:
            last_error = str(error)
    if last_error:
        return f"Kopieren fehlgeschlagen: {last_error}"
    return "Kopieren fehlgeschlagen (wl-copy, xclip oder xsel nötig)"


# --------------------------------------------------------------------------
# Terminal
# --------------------------------------------------------------------------


class Terminal:
    def __init__(self, fd: int = 0) -> None:
        self.fd = fd
        self.saved: list | None = None
        self.raw = False

    def enter_raw(self) -> None:
        if self.raw:
            return
        # Nur beim ersten Mal merken: mpv kann die Einstellungen verändern.
        if self.saved is None:
            self.saved = termios.tcgetattr(self.fd)
        tty.setraw(self.fd)
        self.raw = True

    def leave_raw(self) -> None:
        if not self.raw or self.saved is None:
            return
        termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)
        self.raw = False


def _term_size() -> tuple[int, int]:
    """Aktuelle Terminalgröße direkt vom Ausgabe-FD (nie zwischengespeichert)."""
    try:
        size = os.get_terminal_size(1)
    except OSError:
        return 80, 24
    return max(40, size.columns), max(10, size.lines)


def _write(text: str) -> None:
    sys.stdout.write(text)
    sys.stdout.flush()


def draw(lines: list[str], cursor_row: int = 0, cursor_col: int = 1) -> None:
    body = "\r\n".join(line + "\x1b[K" for line in lines)
    out = "\x1b[H" + body + "\x1b[J"
    if cursor_row:
        out += f"\x1b[{cursor_row};{cursor_col}H"
    out += "\x1b[?25h"
    _write(out)


_render_buffer = StringIO()
# Eine Console für alle Zeilen: build_screen zeichnet bei jedem Tastendruck neu
# und würde sonst dutzende kurzlebige Console-Objekte anlegen.
_render_console = Console(
    file=_render_buffer,
    force_terminal=True,
    color_system="truecolor",
    highlight=False,
    soft_wrap=False,
)


def _render(renderable: object, width: int) -> str:
    _render_buffer.seek(0)
    _render_buffer.truncate(0)
    _render_console.width = width
    _render_console.print(renderable, end="")
    return _render_buffer.getvalue().rstrip("\n")


def _layout(height: int) -> tuple[int, int, int]:
    """Layout-Budgets: (Hinweiszeilen, Leerzeile nach Tabelle, Zeilen unter dem Prompt)."""
    if height >= 15:
        return 2, 1, 3
    if height >= 14:
        return 2, 1, 2
    if height >= 13:
        return 2, 1, 1
    if height >= 12:
        return 2, 0, 1
    if height >= 11:
        return 1, 0, 1
    return 1, 0, 0


def _max_rows(height: int) -> int:
    """Zeilen für die Liste (Rest ist Kopf, Hinweise, Status, Prompt, mpv-Bereich)."""
    hints, gap, reserve = _layout(height)
    return max(1, height - 8 - hints - gap - reserve)


def _clip(text: str, width: int) -> str:
    """Text rechts mit Auslassungszeichen kürzen, damit er in `width` Zellen passt."""
    if cell_len(text) <= width:
        return text
    if width <= 1:
        return "…"[:width]
    kept = ""
    for char in text:
        if cell_len(kept + char) > width - 1:
            break
        kept += char
    return kept + "…"


def _fit_left(text: str, width: int) -> str:
    """Text von links kürzen (für Eingaben: das Ende bleibt sichtbar)."""
    if cell_len(text) <= width:
        return text
    trimmed = text
    while trimmed and cell_len("…" + trimmed) > width:
        trimmed = trimmed[1:]
    return "…" + trimmed


def _input_view(text: str, cursor: int, width: int) -> tuple[str, int]:
    """Eingabe so kürzen, dass der Cursor sichtbar bleibt.

    Gibt den sichtbaren Text und die Cursor-Spalte (in Zellen ab Textanfang)
    zurück. Der Cursor wird auf gültige Positionen begrenzt.
    """
    cursor = max(0, min(cursor, len(text)))
    if cell_len(text) <= width:
        return text, cell_len(text[:cursor])
    if width <= 1:
        return "…"[:width], 0
    # Links so weit kürzen, dass vor dem Cursor Platz bleibt (samt „…“).
    start = 0
    while start < cursor and cell_len(text[start:cursor]) > width - 2:
        start += 1
    prefix = "…" if start > 0 else ""
    room = width - cell_len(prefix)
    # Rechts vom Cursor auffüllen, solange Platz ist („…“ am Ende freilassen).
    end = cursor
    while end < len(text) and cell_len(text[start : end + 1]) <= room - 1:
        end += 1
    while cell_len(prefix + text[start:end] + "…") > width and end > cursor:
        end -= 1
    suffix = "…" if end < len(text) else ""
    shown = prefix + text[start:end] + suffix
    return shown, cell_len(prefix + text[start:cursor])


def _styled_line(parts: list[tuple[str, str]], width: int) -> Text:
    """Eine einzeilige Rich-Text-Zeile bauen, die garantiert in `width` passt."""
    line = Text(no_wrap=True)
    remaining = width
    for chunk, style in parts:
        if remaining <= 0:
            break
        if cell_len(chunk) > remaining:
            chunk = _clip(chunk, remaining)
        line.append(chunk, style=style)
        remaining -= cell_len(chunk)
    return line


# Feste Spaltenbreiten (Rich rechnet pro Spalte 2 Zellen Innenabstand dazu).
NUM_WIDTH = 3
TIME_WIDTH = 8
VIEWS_WIDTH = 7
CHANNEL_WIDTH = 26
DATE_WIDTH = 10
ITEMS_WIDTH = 5
TITLE_MIN_WIDTH = 8


def _table_layout(
    width: int, playlists: bool = False
) -> tuple[bool, bool, bool, int]:
    """Sichtbare Zusatzspalten und Titelbreite für die verfügbare Breite.

    Wird das Fenster schmaler, schrumpft zuerst die Titelspalte bis
    TITLE_MIN_WIDTH; danach fallen Channel, Date und Views weg. Die
    Items-Spalte bleibt im Playlist-Modus immer sichtbar.
    """
    padding = 2  # je 1 Zelle links und rechts
    # Feste Kosten der Spalten # und Time (inkl. Innenabstand).
    fixed = (NUM_WIDTH + padding) + (TIME_WIDTH + padding)
    if playlists:
        fixed += ITEMS_WIDTH + padding
    for show_views, show_channel, show_date in (
        (True, True, True),
        (True, False, True),
        (True, False, False),
        (False, False, False),
    ):
        used = fixed
        if show_views:
            used += VIEWS_WIDTH + padding
        if show_channel:
            used += CHANNEL_WIDTH + padding
        if show_date:
            used += DATE_WIDTH + padding
        # Der Innenabstand der Titelspalte gehört ebenfalls dazu.
        title_width = width - used - padding
        if title_width >= TITLE_MIN_WIDTH:
            return show_views, show_channel, show_date, title_width
    return False, False, False, max(1, width - fixed - padding)


def _cell_text(value: str, width: int, right: bool = False) -> str:
    """Zellinhalt auf genau `width` Zellen bringen (rechts oder links bündig)."""
    clipped = _clip(value, width)
    fill = " " * max(0, width - cell_len(clipped))
    return fill + clipped if right else clipped + fill


def _build_table(
    videos: list[Video],
    selected: int,
    scroll: int,
    width: int,
    rows: int,
    played: set[str],
    playlists: bool = False,
) -> str:
    show_views, show_channel, show_date, title_width = _table_layout(width, playlists)
    # (Spaltenname, Breite, rechtsbündig)
    columns: list[tuple[str, int, bool]] = [
        ("#", NUM_WIDTH, True),
        ("Title", title_width, False),
    ]
    if playlists:
        columns.append(("Items", ITEMS_WIDTH, True))
    columns.append(("Time", TIME_WIDTH, True))
    if show_views:
        columns.append(("Views", VIEWS_WIDTH, True))
    if show_channel:
        columns.append(("Channel", CHANNEL_WIDTH, False))
    if show_date:
        columns.append(("Date", DATE_WIDTH, False))

    def line(cells: list[str]) -> str:
        return "".join(
            " " + _cell_text(value, col_width, right) + " "
            for value, (_, col_width, right) in zip(cells, columns)
        )

    lines = [
        _render(Text(line([name for name, _, _ in columns]), style="bold"), width),
        "─" * width,
    ]
    start = scroll
    for offset, video in enumerate(videos[start : start + rows]):
        number = start + offset + 1
        cells = [str(number), video.title]
        if playlists:
            cells.append(video.items or "–")
        cells.append(video.duration)
        if show_views:
            cells.append(video.views)
        if show_channel:
            cells.append(video.channel)
        if show_date:
            cells.append(video.date)
        is_selected = start + offset == selected
        # Bereits gespielte Videos grün, die Auswahl zusätzlich invertiert.
        style = "green" if video.video_id in played else ""
        if is_selected:
            style = (style + " reverse").strip()
        lines.append(_render(Text(line(cells), style=style or None), width))
    return "\n".join(lines)


def build_screen(state: State) -> tuple[list[str], int, int]:
    width, height = _term_size()
    rows = _max_rows(height)
    hints_count, gap_table, reserve = _layout(height)
    history_mode = state.mode == "history"
    videos = state.history_videos if history_mode else state.videos
    # Im Verlauf immer 20 Einträge (bzw. so viele wie das Terminal fasst).
    window = min(HISTORY_PAGE, rows) if history_mode else rows
    selected = state.history_selected if history_mode else state.selected
    scroll = state.history_scroll if history_mode else state.scroll

    # Fenster um die Auswahl schieben
    if videos:
        if selected < scroll:
            scroll = selected
        elif selected >= scroll + window:
            scroll = selected - window + 1
        scroll = max(0, min(scroll, max(0, len(videos) - window)))
    else:
        scroll = 0
    if history_mode:
        state.history_scroll = scroll
    else:
        state.scroll = scroll

    header = [(" ytcli ", "bold reverse")]
    if history_mode:
        header.append(("  Verlauf", "bold"))
        header.append((f"   {len(videos)} Einträge", "dim"))
        if len(videos) > window:
            end = min(len(videos), scroll + window)
            header.append((f"  ({scroll + 1}–{end})", "dim"))
    elif state.query:
        label = "Playlists" if state.playlists else "Treffer"
        if state.playlists and len(videos) == 1:
            label = "Playlist"
        header.append(("  " + state.query, "bold"))
        header.append((f"   {len(videos)} {label}", "dim"))
        if len(videos) > window:
            end = min(len(videos), scroll + window)
            header.append((f"  ({scroll + 1}–{end})", "dim"))

    lines = [_render(_styled_line(header, width), width), ""]

    if videos:
        lines.extend(
            _build_table(
                videos,
                selected,
                scroll,
                width,
                window,
                state.played,
                playlists=state.playlists and not history_mode,
            ).split("\n")
        )
    else:
        message = (
            "  Noch keine Wiedergaben im Verlauf."
            if history_mode
            else "  Suchbegriff eingeben und Enter drücken."
        )
        lines.append(_render(Text(_clip(message, width), style="dim"), width))

    if gap_table:
        lines.append("")

    download_hints = [
        ("  Ctrl+A", "bold"),
        (" Audio laden  ", "dim"),
        ("Ctrl+V", "bold"),
        (" Video laden  ", "dim"),
        ("Ctrl+Y", "bold"),
        (" Link kopieren", "dim"),
    ]
    if history_mode:
        hint_lines = [
            download_hints + [("  h", "bold"), (" neu laden", "dim")],
            [
                ("  ↑/↓", "bold"),
                (" scrollen  ", "dim"),
                ("Enter", "bold"),
                (" abspielen  ", "dim"),
                ("Shift+Enter", "bold"),
                (" Audio  ", "dim"),
                ("Esc", "bold"),
                (" zurück  ", "dim"),
                ("q/e", "bold"),
                (" beenden", "dim"),
            ],
        ]
    else:
        hint_lines = [
            download_hints + [("  h", "bold"), (" Verlauf", "dim")],
            [
                ("  ↑/↓", "bold"),
                (" wählen  ", "dim"),
                ("Enter", "bold"),
                (" abspielen  ", "dim"),
                ("Shift+Enter", "bold"),
                (" Audio  ", "dim"),
                ("Esc", "bold"),
                (" löschen  ", "dim"),
                ("q/e", "bold"),
                (" beenden", "dim"),
            ],
        ]
    for hint in hint_lines[:hints_count]:
        lines.append(_render(_styled_line(hint, width), width))
    lines.append("")
    lines.append(
        _render(
            Text(
                _clip("  " + state.status, width),
                style=state.status_style,
                no_wrap=True,
            ),
            width,
        )
    )
    lines.append("")

    prompt = " > "
    available = max(1, width - cell_len(prompt) - 1)
    buffer, cursor_offset = _input_view(state.buffer, state.cursor, available)
    lines.append(_render(Text(prompt + buffer, no_wrap=True), width))

    cursor_row = len(lines)
    cursor_col = cell_len(prompt) + cursor_offset + 1
    # Reserve unter dem Prompt: mpv schreibt seine Ausgabe erst darunter.
    # Bei einem Fehler stehen dort stattdessen die Meldungen, damit man sie
    # lesen kann, bevor der nächste Tastendruck den Bildschirm neu zeichnet.
    extra: list[str] = []
    if state.error_message and reserve:
        for raw_line in state.error_message.splitlines():
            for line in textwrap.wrap(
                raw_line, width=max(10, width - 2), break_long_words=True
            ) or [""]:
                extra.append(_render(Text(_clip("  " + line, width), style="red"), width))
                if len(extra) >= reserve:
                    break
            if len(extra) >= reserve:
                break
    lines.extend(extra + [""] * (reserve - len(extra)))
    return lines, cursor_row, cursor_col


# --------------------------------------------------------------------------
# Tastatur
# --------------------------------------------------------------------------


def enable_extended_keys() -> None:
    """Shift+Enter unterscheidbar machen (kitty-Protokoll / xterm)."""
    _write("\x1b[>4;2m")  # xterm modifyOtherKeys level 2
    if _supports_kitty_keys():
        _write("\x1b[>1u")


def disable_extended_keys() -> None:
    _write("\x1b[>4m\x1b[<u")


def _supports_kitty_keys() -> bool:
    term = os.environ.get("TERM", "")
    program = os.environ.get("TERM_PROGRAM", "")
    if "KITTY_WINDOW_ID" in os.environ:
        return True
    return any(
        name in term for name in ("kitty", "foot", "wezterm", "ghostty")
    ) or program in {"WezTerm", "iTerm.app", "ghostty", "kitty"}


_CSI_KEYS = {
    "\x1b[A": "up",
    "\x1bOA": "up",
    "\x1b[B": "down",
    "\x1bOB": "down",
    "\x1b[C": "right",
    "\x1bOC": "right",
    "\x1b[D": "left",
    "\x1bOD": "left",
    "\x1b[H": "home",
    "\x1bOH": "home",
    "\x1b[1~": "home",
    "\x1b[7~": "home",
    "\x1b[F": "end",
    "\x1bOF": "end",
    "\x1b[4~": "end",
    "\x1b[8~": "end",
    "\x1b[5~": "pageup",
    "\x1b[6~": "pagedown",
    "\x1b[3~": "delete",
    "\x1b[13;2u": "shift_enter",
    "\x1b[13;2~": "shift_enter",
    "\x1b[27;2;13~": "shift_enter",
    "\x1b[13;5u": "ctrl_enter",
    "\x1b[27;5;13~": "ctrl_enter",
}

_CONTROL_KEYS = {
    "\x01": "ctrl_a",
    "\x16": "ctrl_v",
    "\x03": "quit",
    "\x04": "quit",
    "\x05": "ctrl_a",
    "\x0b": "ctrl_a",
    "\x0c": "redraw",
    "\x08": "backspace",
    "\x15": "clear_input",
    "\x17": "delete_word",
    "\x19": "copy_link",
    "\r": "enter",
    "\n": "enter",
    "\t": "tab",
    "\x7f": "backspace",
}

_CSI_U = re.compile(r"\x1b\[(\d+)(?:;(\d+))?(?:;(\d+))?u")
_CSI_TILDE = re.compile(r"\x1b\[27;(\d+);(\d+)~")


def _parse_sequence(sequence: str) -> tuple[str, str]:
    if sequence == "\x1b":
        # Ein einzelnes Escape (nicht jeder Terminal sendet CSI 27 u).
        return "esc", ""
    if sequence in _CSI_KEYS:
        return _CSI_KEYS[sequence], ""
    if sequence in _CONTROL_KEYS:
        return _CONTROL_KEYS[sequence], ""
    match = _CSI_U.match(sequence)
    if match:
        codepoint = int(match.group(1))
        modifiers = int(match.group(2) or 1) - 1
        text_codepoints = match.group(3)
        if text_codepoints and not (modifiers & 6):
            text = "".join(chr(int(part)) for part in text_codepoints.split(":"))
            if text.isprintable() and text:
                return "text", text
        return _modified_key(codepoint, modifiers)
    match = _CSI_TILDE.match(sequence)
    if match:
        modifiers = int(match.group(1)) - 1
        return _modified_key(int(match.group(2)), modifiers)
    return "unknown", ""


def _modified_key(codepoint: int, modifiers: int) -> tuple[str, str]:
    """Gemeinsame Auswertung von kitty-CSI-u und xterm-modifyOtherKeys."""
    shift, alt, ctrl = modifiers & 1, bool(modifiers & 2), bool(modifiers & 4)
    if ctrl and alt:
        return "unknown", ""
    if ctrl:
        if codepoint == ord("a"):
            return "ctrl_a", ""
        if codepoint == ord("v"):
            return "ctrl_v", ""
        if codepoint in (ord("c"), ord("d")):
            return "quit", ""
        if codepoint == ord("u"):
            return "clear_input", ""
        if codepoint == ord("w"):
            return "delete_word", ""
        if codepoint == ord("l"):
            return "redraw", ""
        if codepoint == ord("y"):
            return "copy_link", ""
        return "unknown", ""
    if codepoint in (13, 10):
        return ("shift_enter" if shift else "enter"), ""
    if codepoint == 127:
        return "backspace", ""
    if codepoint == 27:
        return "esc", ""
    if codepoint < 32:
        return "unknown", ""
    char = chr(codepoint)
    if char.isprintable():
        return "text", char
    return "unknown", ""


def _read_more(count: int, timeout: float = 0.05) -> bytes:
    data = b""
    while len(data) < count:
        ready, _, _ = select.select([0], [], [], timeout)
        if not ready:
            break
        data += os.read(0, 1)
    return data


_resize_pending = False


def _on_resize(signum: int, frame: object) -> None:
    global _resize_pending
    _resize_pending = True


def read_key() -> tuple[str, str]:
    """Nächste Taste lesen; bei einer Größenänderung sofort "resize" melden."""
    global _resize_pending
    while True:
        if _resize_pending:
            _resize_pending = False
            return "resize", ""
        ready, _, _ = select.select([0], [], [], 0.25)
        if ready:
            break
    first = os.read(0, 1)
    if not first:
        return "quit", ""
    if first == b"\x1b":
        sequence = b"\x1b"
        while True:
            ready, _, _ = select.select([0], [], [], 0.03)
            if not ready:
                break
            sequence += os.read(0, 1)
            if _escape_complete(sequence):
                break
        return _parse_sequence(sequence.decode("utf-8", "replace"))
    if first[0] < 0x80:
        decoded = first.decode("latin-1")
        name, _ = _parse_sequence(decoded)
        if name != "unknown":
            return name, ""
        if decoded.isprintable():
            return "text", decoded
        return "unknown", ""
    length = 2
    if first[0] >= 0xF0:
        length = 4
    elif first[0] >= 0xE0:
        length = 3
    raw = first + _read_more(length - 1)
    text = raw.decode("utf-8", "replace")
    if text.isprintable():
        return "text", text
    return "unknown", ""


def _escape_complete(sequence: bytes) -> bool:
    if len(sequence) < 2:
        return False
    kind = sequence[1:2]
    if kind == b"[":
        return len(sequence) >= 3 and 0x40 <= sequence[-1] <= 0x7E
    if kind == b"O":
        return len(sequence) >= 3
    return True


# --------------------------------------------------------------------------
# Hauptschleife
# --------------------------------------------------------------------------


def _move(state: State, step: int) -> None:
    videos = state.active_videos
    if not videos:
        return
    if state.mode == "history":
        # Endlos scrollen: nach dem letzten Eintrag wieder von vorne.
        state.history_selected = (state.history_selected + step) % len(videos)
        return
    state.selected = max(0, min(len(videos) - 1, state.selected + step))


def _check_environment() -> list[str]:
    """Fehlende Voraussetzungen vor dem Start verständlich melden."""
    problems: list[str] = []
    if sys.version_info < (3, 10):
        major, minor = sys.version_info[:2]
        problems.append(f"Python 3.10 oder neuer nötig (gefunden: {major}.{minor}).")
    if not shutil.which("mpv"):
        problems.append(
            "mpv nicht gefunden – bitte installieren "
            "(z. B. „sudo pacman -S mpv“ oder „sudo apt install mpv“)."
        )
    if _ytdlp_command() is None:
        problems.append(
            "yt-dlp nicht gefunden – bitte installieren („uv sync“ im Projektordner "
            "oder „pip install yt-dlp“)."
        )
    return problems


def main() -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("ytcli benötigt ein Terminal (kein Pipe-Betrieb).", file=sys.stderr)
        return 1
    problems = _check_environment()
    if problems:
        for problem in problems:
            print(f"ytcli: {problem}", file=sys.stderr)
        return 1

    terminal = Terminal()
    # Verzeichnis merken, aus dem ytcli gestartet wurde (Ziel für Downloads).
    start_dir = Path.cwd()
    history = History()
    state = State(played=history.played)
    if not history.writable:
        state.status = f"Verlauf nicht speicherbar: {history.path}"
        state.status_style = "yellow"
    signal.signal(signal.SIGWINCH, _on_resize)
    enable_extended_keys()
    try:
        terminal.enter_raw()
        while True:
            draw(*build_screen(state))
            name, value = read_key()
            if name == "resize":
                # Fenstergröße hat sich geändert: neu vermessen und neu zeichnen.
                continue
            # Fehlermeldung unter dem Prompt gilt bis zur nächsten Eingabe.
            state.error_message = ""
            _, height = _term_size()
            rows = _max_rows(height)

            if name == "quit":
                break
            if name == "text":
                state.buffer = (
                    state.buffer[: state.cursor] + value + state.buffer[state.cursor:]
                )
                state.cursor += len(value)
                state.status = ""
            elif name == "backspace":
                if state.cursor > 0:
                    state.buffer = (
                        state.buffer[: state.cursor - 1] + state.buffer[state.cursor:]
                    )
                    state.cursor -= 1
            elif name == "delete":
                if state.cursor < len(state.buffer):
                    state.buffer = (
                        state.buffer[: state.cursor] + state.buffer[state.cursor + 1:]
                    )
            elif name == "left":
                state.cursor = max(0, state.cursor - 1)
            elif name == "right":
                state.cursor = min(len(state.buffer), state.cursor + 1)
            elif name == "clear_input":
                state.buffer = ""
                state.cursor = 0
            elif name == "delete_word":
                prefix = re.sub(r"\s*\S*$", "", state.buffer[: state.cursor])
                state.buffer = prefix + state.buffer[state.cursor:]
                state.cursor = len(prefix)
            elif name == "esc":
                if state.buffer:
                    state.buffer = ""
                    state.cursor = 0
                elif state.mode == "history":
                    state.mode = "search"
            elif name == "up":
                _move(state, -1)
            elif name == "down":
                _move(state, 1)
            elif name == "pageup":
                _move(state, -rows)
            elif name == "pagedown":
                _move(state, rows)
            elif name == "home":
                if state.buffer:
                    state.cursor = 0
                elif state.active_videos:
                    if state.mode == "history":
                        state.history_selected = 0
                    else:
                        state.selected = 0
            elif name == "end":
                if state.buffer:
                    state.cursor = len(state.buffer)
                elif state.active_videos:
                    if state.mode == "history":
                        state.history_selected = len(state.history_videos) - 1
                    else:
                        state.selected = len(state.videos) - 1
            elif name == "enter":
                # Befehle wirken erst nach Enter, nicht schon beim Tippen.
                command = state.buffer.strip()
                if command:
                    lowered = command.lower()
                    if lowered in ("q", "quit", "exit", "e", "ende"):
                        break
                    if lowered in ("h", "history", "verlauf"):
                        state.buffer = ""
                        state.cursor = 0
                        open_history(state, history)
                        continue
                    # „p <Text>“ sucht nur nach Playlists (Roh-Eingabe prüfen,
                    # damit das Leerzeichen hinter dem p nicht verloren geht).
                    run_search(
                        state, playlists=state.buffer.startswith(("p ", "P "))
                    )
                else:
                    play(terminal, state, history, audio_only=False)
            elif name in ("shift_enter", "ctrl_enter"):
                play(terminal, state, history, audio_only=True)
            elif name == "ctrl_a":
                download_media(terminal, state, start_dir, audio_only=True)
            elif name == "ctrl_v":
                download_media(terminal, state, start_dir, audio_only=False)
            elif name == "copy_link":
                videos = state.active_videos
                if not videos:
                    state.status = "Kein Eintrag zum Kopieren"
                    state.status_style = "yellow"
                else:
                    video = videos[min(state.active_selected, len(videos) - 1)]
                    error = copy_link(video.url)
                    if error:
                        state.status = error
                        state.status_style = "red"
                    else:
                        state.status = f"Link kopiert: {video.url}"
                        state.status_style = "green"
    finally:
        terminal.leave_raw()
        disable_extended_keys()
        _write("\x1b[0m\x1b[?25h\x1b[2J\x1b[H")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
