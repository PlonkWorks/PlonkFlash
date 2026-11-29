# esp-web-tools 10.5.2 (vendored)

The browser-side flasher behind the Flash button: <https://github.com/esphome/esp-web-tools>,
Apache-2.0 (`LICENSE`). Served from this site instead of a CDN, so the page never runs JavaScript
fetched live from somewhere else.

| | |
|---|---|
| Source | npm `esp-web-tools@10.5.2`, files from its `dist/web/` (the self-contained browser build) |
| Fetched | 2026-11-29 |
| Checked | the tarball's sha512 matched npm's published integrity: `sha512-i5qsHv1bnrb/9gmKEN7qIaDTMOMy6OctrgFVXStrU2s79erY2Z7IKydveNk0eDhQTarfwyR4eXspOUIF6kYawg==` |
| Bundled inside | lit (BSD-3-Clause), esptool-js (Apache-2.0), @material/web (Apache-2.0), @improv-wifi/serial-sdk (Apache-2.0), tslib (0BSD). The minified build dropped their licence headers, so their full licence texts are in `THIRD-PARTY-LICENSES.md`. |

**Updating:** fetch the new version's tarball, check its sha512 against `npm view esp-web-tools@<v> dist.integrity`,
copy `dist/web/*.js` and `LICENSE` into a new `esp-web-tools-<v>/` folder, point `ESP_WEB_TOOLS` in
`app/main.py` at it, and delete the old folder. Don't edit these files.
