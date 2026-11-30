# Public release keys

| File | Fingerprint | What it's for |
|---|---|---|
| `release-current.pub.pem` | `SHA256:31c4fa3c…ac78feb5` | Checks every release. Its private half is the `release` environment's secret. |
| `release-next.pub.pem` | `SHA256:ac3aa490…72695947` | Trusted by firmware too, unused until a rotation. Its private half is offline only. |

## App-signing keys (`apps/`)

Some apps check every update's ESP-IDF signature themselves; PlonkFlash's sign job signs such an app
with its project's key (docs/RELEASING.md). Only the public halves are here, so the sign job can check
its own work against a COMMITTED key.

| File | Fingerprint | What it's for |
|---|---|---|
| `apps/plonkadventure.pub.pem` | `SHA256:95cc19ca…502de03f` | PlonkAdventure's game key: the same file as PlonkAdventure-client `firmware/keys/firmware_signing_pub.pem`. Its private half is the `release` environment's secret `PLONKADV_APP_SIGNING_KEY`, and stays on Odin (`~/.config/plonkadv/`) + Aaron's password manager. |

Made by Aaron on Odin, 2026-11-29 (`docs/KEYS.md` has the full fingerprints and the procedure).
They're public halves only, safe to publish.

**Never put a private key (`.pem` without `.pub`) in this folder.** `.gitignore` refuses
`*.pem` files that aren't `*.pub.pem`, and push protection is on as a second net.
