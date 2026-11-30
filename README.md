# PlonkFlash

One home for flashing and updating PlonkWorks firmware: a public web flasher at
`flash.plonklab.com` (public projects for everyone, private ones per user) and signed
over-the-air updates from `ota.plonklab.com`, served from grendle.

The plan is in [`docs/PLAN.md`](docs/PLAN.md); its dated updates at the top set the current
order (the web flasher first). This replaces the old Forgejo PlonkFlash fork, which keeps
running at `flash.plonk.lab` until it's retired.

## What's here

| Path | What it is |
|---|---|
| `server/` | **The web app** (FastAPI + SQLite): project pages with the Flash button, release files, the publish API, `/healthz` |
| `server/app/publish.py` | What a release must pass before it's stored: token, signature, format, project + chip + board, images, newer version |
| `server/app/admin.py` | `plonkflash-admin`: registering projects, invites, grants, reset links |
| `server/app/access.py` | **Who sees which project** (public, or private + granted): the one place it's decided |
| `server/app/auth.py`, `accounts.py`, `account_pages.py` | Accounts: passwords, sessions, TOTP, CSRF, invites. How to use them: [`docs/ACCOUNTS.md`](docs/ACCOUNTS.md) |
| `server/app/static/vendor/` | esp-web-tools, served from here instead of a CDN (with its licences) |
| `plonkmanifest/` | The manifest's rules, shared by the server and `tools/plonk-release` so they can't disagree |
| `tools/esp_app_sign.py` | Signs an ESP-IDF app (Secure Boot V2 format, ECDSA P-256) and builds a factory image around it, for projects whose app checks its updates (PlonkAdventure). Standard library + `openssl`, checked against Espressif's espsecure in the tests. |
| `tools/plonk-release` | Makes, signs and checks manifests. Standard library + `openssl` only, so it's safe in the signing job. |
| [`docs/MANIFEST.md`](docs/MANIFEST.md) | The signed release manifest: every field, the signature, what a device checks |
| [`docs/KEYS.md`](docs/KEYS.md) | The two release keys, where each half lives, how to make and rotate them |
| `tests/` | Everything above, including the test vectors that PlonkOTA checks too |
| `keys/` | The public release keys |

## Running it locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q

# The server, with the test-vector key trusted (for trying pages, never for real releases):
export PLONKFLASH_DATA_DIR=/tmp/plonkflash PLONKFLASH_PUBLISH_TOKEN=dev-token \
       PLONKFLASH_TRUSTED_KEYS=$PWD/tests/vectors/test-signing.pub.pem PYTHONPATH=$PWD:$PWD/server
.venv/bin/python -m app.admin project add --id plonkwave --name PlonkWave --chip ESP32-S3 --board m5stack-cores3
.venv/bin/python -m uvicorn --factory app.main:create_app --app-dir server --port 8765
```

## Deploying

grendle runs it: `Dockerfile` builds the image (Python 3.13 on Debian 13, uid/gid 10001, only
the public keys inside) and `deploy/compose.yml` runs it next to Caddy, read-only, with no
capabilities, listening on `127.0.0.1:8100` only. The install script lives in **plonklab-ops**
(`tools/grendle/plonkflash-install-*.sh`): it builds a pinned commit of this repo, so what runs
is always a known commit.

**Never flash a test-vector release onto a board.** Its "factory.bin" is a 52-byte text file;
written at 0x0 it overwrites the bootloader, and the board then needs a proper flash over USB.
