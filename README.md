# PlonkFlash

One home for flashing and updating PlonkWorks firmware: a public web flasher at
`flash.plonklab.com` (public projects for everyone, private ones per user) and signed
over-the-air updates from `ota.plonklab.com`, served from grendle.

The plan is in [`docs/PLAN.md`](docs/PLAN.md). This replaces the old Forgejo PlonkFlash fork,
which keeps running at `flash.plonk.lab` until it's retired.

## What's here so far (Phase 2: signing and the manifest)

| Path | What it is |
|---|---|
| [`docs/MANIFEST.md`](docs/MANIFEST.md) | The signed release manifest: every field, the signature, what a device checks |
| [`docs/KEYS.md`](docs/KEYS.md) | The two release keys, where each half lives, how to make and rotate them |
| `tools/plonk-release` | Makes, signs and checks manifests. Standard library + `openssl` only, so it's safe to run in the signing job. |
| `tests/vectors/` | Fixed signed examples and broken copies, checked here and on the device |
| `keys/` | The public release keys (once made) |

```bash
tools/plonk-release --help
python3 -m pytest -q          # needs: pip install -r requirements-dev.txt
```
