# Fonts (served from this site, not Google Fonts)

plonklab.com loads its fonts from Google Fonts. This site serves them itself instead: its CSP only
lets the page load files from its own server (the same reason esp-web-tools is vendored).

| Files | Font | Licence |
|---|---|---|
| `Baveuse3D.ttf` | Baveuse 3D by Ray Larabie: the wordmark, as on plonklab.com | Public domain, per Aaron, who has used it since 1999. (The file's own copyright line reads "© 2000 Ray Larabie. This font is freeware.") |
| `Silkscreen-Regular.ttf`, `Silkscreen-Bold.ttf` | Silkscreen: pixel headings, and the wordmark's fallback | SIL Open Font License 1.1, `OFL-Silkscreen.txt` |
| `IBMPlexMono-{Regular,Medium,SemiBold,Bold}.ttf` | IBM Plex Mono: everything else | SIL Open Font License 1.1, `OFL-IBMPlexMono.txt` (Reserved Font Name "Plex": fine for unmodified copies like these) |

**Sources:**
- `Baveuse3D.ttf`: copied from plonklab.com's `/assets/fonts/Baveuse3D.ttf` on 2026-11-29
  (sha256 `80ed3fd66f7f2b96da8fadd316b6b70b8cbedd128fb58145a6069676c0f8da4b`).
- The rest: `github.com/google/fonts` at commit `5026800714d07231937d92eb4cceabf06e05d74e`
  (`ofl/silkscreen/`, `ofl/ibmplexmono/`), fetched 2026-11-29. Each file's git blob hash matched
  what GitHub reports for that commit.

All files are unmodified.
