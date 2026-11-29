# Public release keys

| File | Fingerprint | What it's for |
|---|---|---|
| `release-current.pub.pem` | `SHA256:31c4fa3c…ac78feb5` | Checks every release. Its private half is the `release` environment's secret. |
| `release-next.pub.pem` | `SHA256:ac3aa490…72695947` | Trusted by firmware too, unused until a rotation. Its private half is offline only. |

Made by Aaron on Odin, 2026-11-29 (`docs/KEYS.md` has the full fingerprints and the procedure).
They're public halves only, safe to publish.

**Never put a private key (`.pem` without `.pub`) in this folder.** `.gitignore` refuses
`*.pem` files that aren't `*.pub.pem`, and push protection is on as a second net.
