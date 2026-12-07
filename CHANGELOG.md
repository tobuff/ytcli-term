# Changelog

All notable changes to ytcli are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions use
[semantic versioning](https://semver.org/).

## [0.1.1] – 2026-12-07

Release polish for the first published version; the program itself is
unchanged.

### Added

- `CHANGELOG.md`, linked from the project metadata and the README.
- README badges for PyPI version, supported Python versions and license.

### Changed

- Declared the project as `Development Status :: 4 - Beta` and added the
  `Topic :: Terminals` classifier.

## [0.1.0] – 2026-12-07

First release, published to PyPI as `ytcli-term`.

### Added

- Search YouTube straight from the terminal and play results with mpv:
  `Enter` for video (max. 1080p), `Shift+Enter`/`Ctrl+A` for audio only.
- Playlist search with `p <query>` and an extra “Items” column.
- History (`h` + `Enter`) stored in `history.json`, with played entries shown
  in green.
- Copy the selected link with `Ctrl+Y` (`wl-copy`, `xclip` or `xsel`).
- MPRIS metadata so `playerctl` and Waybar can show and control playback.
- On mpv errors, an optional fallback that pipes yt-dlp through mpv.
- Responsive table that drops columns on narrow terminals.

[0.1.1]: https://github.com/tobuff/ytcli-term/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/tobuff/ytcli-term/releases/tag/v0.1.0
