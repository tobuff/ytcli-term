# ytcli

[![PyPI](https://img.shields.io/pypi/v/ytcli-term)](https://pypi.org/project/ytcli-term/)
[![Python](https://img.shields.io/pypi/pyversions/ytcli-term)](https://pypi.org/project/ytcli-term/)
[![License](https://img.shields.io/badge/license-0BSD-blue.svg)](https://github.com/tobuff/ytcli-term/blob/main/LICENSE)

A minimal YouTube frontend for the terminal. Search, select and play videos directly with mpv.

```text
 ytcli   trap christmas   20 results

  #  Title                                      Time   Views  Channel
 ──────────────────────────────────────────────────────────────────────────
  1  TRAP CHRISTMAS                             3:23      1M  Emmanuel N P…
  2  HERE COMES SANTA CLAUS (TRAP REMIX)        2:20     28M  Trap Music N…
  3  CHRISTMAS TRAP MUSIC MIX 🎅             1:02:29    963K  Trap Music N…
  4  Ronettes - Sleigh Bells (Trap Remix)       2:12     26M  TrapMusicHDT…
  5  CHRISTMAS TRAP MIX 2025                 1:02:29      5M  Dream the Tr…
  6  Jingle Bells (Trap Remix)                  1:53      5M  TrapMusicHD

  Ctrl+A audio download  Ctrl+V video download  Ctrl+Y copy link
  ↑/↓ select  Enter play/search  Shift+Enter audio  h history  Esc clear  q/e quit

 ♪ Audio: CHRISTMAS TRAP MIX 2025 is playing ...

 >
```

## ✨ Features

- 🔎 Search YouTube videos and playlists
- ▶️ Play videos with mpv
- 🎧 Audio-only playback
- ⬇️ Download the audio track (`Ctrl+A`) or the video (`Ctrl+V`, max. 1080p) of a result to the directory you started ytcli from
- ✏️ Edit the search query with cursor movement (`←`/`→`, `Home`/`End`, `Delete`)
- 📜 Playback history
- 🔗 Copy video links
- ⌨️ Keyboard-driven interface
- Uses YouTube's internal **Innertube API** to retrieve search results, with yt-dlp as a fallback.
- **No login, API key or access token required.** Just install and run.

## 📦 Installation

**Requirements:** Python 3.10+, mpv and yt-dlp.

```bash
pip install ytcli-term
```

Or with uv:

```bash
uv tool install ytcli-term
```

Install system dependencies on Arch / Manjaro:

```bash
sudo pacman -S mpv yt-dlp
```

## 🚀 Usage

```bash
ytcli
```

Type a search query and press `Enter`. Select a result with the arrow keys and press `Enter` to play.

## ⌨️ Keyboard shortcuts

| Key | Action |
|---|---|
| `Enter` | Search / play selected video |
| `Shift+Enter` / `Ctrl+Enter` | Play audio only |
| `Ctrl+A` | Download the audio track of the selected entry to the directory ytcli was started from |
| `Ctrl+V` | Download the video (max. 1080p) of the selected entry to the directory ytcli was started from |
| `←` / `→` | Move the cursor in the input |
| `Home` / `End` | Move the cursor to the start/end of the input (with empty input: first/last result) |
| `Delete` | Delete the character after the cursor |
| `p <query>` | Search playlists |
| `↑` / `↓` | Select result |
| `PgUp` / `PgDn` | Scroll results |
| `h` + `Enter` | Open history |
| `Esc` | Clear input / back |
| `Ctrl+U` | Clear input |
| `Ctrl+W` | Delete the word before the cursor |
| `Ctrl+Y` | Copy video link |
| `q` + `Enter` | Quit |

## ⚙️ Optional

- `mpv-mpris` – Media controls and metadata in Waybar / playerctl
- `wl-copy`, `xclip` or `xsel` – Copy links to clipboard

## 📜 License

[0BSD](https://github.com/tobuff/ytcli-term/blob/main/LICENSE)
