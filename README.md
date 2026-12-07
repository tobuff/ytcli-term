# ytcli

[![PyPI](https://img.shields.io/pypi/v/ytcli-term?label=PyPI)](https://pypi.org/project/ytcli-term/)
[![Python versions](https://img.shields.io/pypi/pyversions/ytcli-term.svg)](https://pypi.org/project/ytcli-term/)
[![License: 0BSD](https://img.shields.io/badge/license-0BSD-blue.svg)](https://github.com/tobuff/ytcli-term/blob/main/LICENSE)

A minimalist YouTube frontend for your terminal: type a query, pick a result
with the arrow keys, press Enter — mpv plays it. No browser, no clicks, no
distractions.

```
 ytcli   lofi hip hop   20 results
 ────────────────────────────────────────────────────────────────────
  #  Title                                          Time   Views …
  1  lofi hip hop radio 📚 beats to relax/study to  LIVE   live  …
  2  Chill Lofi Mix [chill lo-fi hip hop beats]     1:44:52  36M …
```

![ytcli showing search results in a terminal](https://raw.githubusercontent.com/tobuff/ytcli-term/main/screenshot.png)

## Dependencies

| Needed | For |
| --- | --- |
| Python ≥ 3.10 | Runtime |
| [rich](https://github.com/Textualize/rich) | Terminal interface |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | YouTube search and stream extraction |
| [mpv](https://mpv.io/) | Playback |
| `mpv-mpris` *(optional)* | title and control via MPRIS (playerctl, Waybar) |
| `wl-copy`, `xclip` or `xsel` *(optional)* | copy a link with `Ctrl+Y` |

ytcli prefers `.venv/bin/yt-dlp` next to the script, then `yt-dlp` from `PATH`,
then the Python module. If `mpv`, `yt-dlp`, `rich` or a Unix terminal is
missing, it stops right away with a readable message instead of a traceback.

## Installation

From PyPI:

```bash
pip install ytcli-term        # or: uv tool install ytcli-term
```

The command it installs is `ytcli`; the distribution is called `ytcli-term`
because `ytcli` is already taken on PyPI.

From source:

```bash
uv sync
uv run ytcli
```

Without uv:

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/ytcli
```

`mpv` and `yt-dlp` must be available; on Arch/Manjaro for example
`sudo pacman -S mpv mpv-mpris`, on Debian/Ubuntu `sudo apt install mpv`.

## Keys

Commands run **only after Enter** — typing alone does nothing.

| Key | Action |
| --- | --- |
| text + `Enter` | search |
| `p <text>` + `Enter` | search playlists only (adds an “Items” column) |
| `Enter` (empty input) | play the selected entry as video (max. 1080p) |
| `Shift+Enter` / `Ctrl+A` | play the selected entry as audio (best quality) |
| `↑` `↓`, `PgUp` `PgDn`, `Home` `End` | move the selection |
| `h` + `Enter` | open history (inside history: reload) |
| `Esc` | clear the input; inside history: back to search |
| `Ctrl+Y` | copy the selected entry’s link |
| `q` / `e` + `Enter`, `Ctrl+C`, `Ctrl+D` | quit |
| `Ctrl+U`, `Ctrl+W`, `Ctrl+L`, `Backspace` | clear input, delete word, redraw, delete character |

Entries you already played are shown in **green**. When the window gets narrow,
the title shrinks first, then the channel, date and views columns drop away;
resizing redraws immediately.

## Playback and errors

mpv runs in the foreground of your terminal so its progress bar and status line
update in place. If mpv reports an error, the message appears below the prompt
and ytcli asks:

- `Enter` — retry through yt-dlp (downloads the stream and pipes it into mpv)
- `Esc` — cancel

## History

Every played video is stored as JSON with timestamp, title, channel, duration
and URL. The location is:

1. `history.json` **next to `ytcli.py`**, if that file already exists, so
   existing histories keep working,
2. otherwise `~/.local/share/ytcli/history.json`.

The second case keeps installed copies working even when the program folder is
read-only. If the history cannot be written, the status line says so at startup
and playback still works.

## Files

| File | Purpose |
| --- | --- |
| `ytcli.py` | the whole program |
| `pyproject.toml`, `uv.lock` | dependencies (`rich`, `yt-dlp`) and packaging (`ytcli-term`) |
| `CHANGELOG.md` | what changed between releases |
| `history.json` | playback history (optional, created on demand) |

## Troubleshooting

- **“This video is not available” although it plays in a browser**: usually an
  outdated yt-dlp. Compare `.venv/bin/yt-dlp --version` (preferred) with
  `yt-dlp --version` on your `PATH` and update, e.g. with `uv lock --upgrade`.
- **No status line during playback**: mpv needs a real terminal; inside pipes
  or background processes it does not draw the OSD bar.
- **`Ctrl+Y` reports “Kopieren fehlgeschlagen”**: install `wl-copy` (Wayland),
  `xclip` or `xsel` (X11).
- **No title in Waybar/playerctl**: install `mpv-mpris` (on Arch:
  `sudo pacman -S mpv-mpris`).

## License

0BSD (BSD Zero Clause) — do whatever you want with it; no attribution is
required. See [LICENSE](LICENSE).
