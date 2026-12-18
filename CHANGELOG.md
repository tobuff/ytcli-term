# Changelog

All notable changes to ytcli are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions use
[semantic versioning](https://semver.org/).

## [0.1.3] – 2026-12-18

### Fixed

- Search no longer appears to hang on networks without working IPv6:
  YouTube resolves to several unreachable IPv6 addresses before IPv4, and
  urllib waited for each one until its timeout. IPv4 addresses are now tried
  first, with IPv6 kept as a fallback.

## [0.1.2] – 2026-12-07

Documentation-only release; the program itself is unchanged.

### Changed

- Rewrote the README around features, installation, usage and shortcuts,
  with a fresh terminal excerpt instead of the old screenshot.
- Pointed the license badge and license link at absolute URLs so they resolve
  on PyPI as well.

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

[0.1.3]: https://github.com/tobuff/ytcli-term/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/tobuff/ytcli-term/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/tobuff/ytcli-term/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/tobuff/ytcli-term/releases/tag/v0.1.0
