# Fonts (served from this site, not Google Fonts)

plonklab.com loads these from Google Fonts. This site serves them itself instead: its CSP only
lets the page load files from its own server (the same reason esp-web-tools is vendored).

| Files | Font | Licence |
|---|---|---|
| `Silkscreen-Regular.ttf`, `Silkscreen-Bold.ttf` | Silkscreen, the pixel headings and the wordmark | SIL Open Font License 1.1, `OFL-Silkscreen.txt` |
| `IBMPlexMono-{Regular,Medium,SemiBold,Bold}.ttf` | IBM Plex Mono, everything else | SIL Open Font License 1.1, `OFL-IBMPlexMono.txt` (Reserved Font Name "Plex": fine for unmodified copies like these) |

**Source:** `github.com/google/fonts` at commit `5026800714d07231937d92eb4cceabf06e05d74e`
(`ofl/silkscreen/`, `ofl/ibmplexmono/`), fetched 2026-11-29. Each file's git blob hash matched
what GitHub reports for that commit. Unmodified.

**Not here:** plonklab.com's big wordmark uses *Baveuse 3D*, a third-party font with its own
licence. It isn't copied into this public repo; the wordmark here uses Silkscreen Bold, which is
also plonklab.com's own fallback for it.
