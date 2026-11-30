# Releasing firmware through PlonkFlash

How a firmware release gets from a merge to `flash.plonklab.com`, and the one-time setup behind
it. The design (central signing) is in `docs/PLAN.md`, Update 1. The keys are in `docs/KEYS.md`.

## A release, step by step

```
 firmware repo (e.g. PlonkWave)                PlonkFlash (this repo)                     grendle
 ─────────────────────────────                 ──────────────────────                     ───────
 1. bump VERSION on develop,
    merge develop -> main
 2. release.yml builds (no secrets):
    <Name>-factory-x.y.z.bin,
    <Name>-Launcher-x.y.z.bin, build-info.json
    -> artifact "release"
    and opens "🔏 Sign <Repo> x.y.z"  ──────▶  3. Aaron runs the command from the issue:
                                                  GH_TOKEN=$(gh auth token -u plonklab) \
                                                  gh workflow run sign.yml -R PlonkWorks/PlonkFlash \
                                                     --ref main -f repo=<Repo> -f run_id=<id>
                                               4. check   (env "check")   provenance via GitHub's API,
                                                                          manifest, summary table
                                               5. sign    (env "release") waits for Aaron's APPROVAL,
                                                                          signs, verifies
                                               6. publish (env "publish") ─── POST /api/v1/publish ──▶ 7. checks it all
                                                                                                      again, stores it
                                               8. "It's live": webflash.json shows the new version
 9. Kate closes the Sign issue
```

**As Aaron, not the bot:** on Odin `gh` runs as kate-plonkbot by default, and the bot can't start
workflows, hence `GH_TOKEN=$(gh auth token -u plonklab)`.

**What the check job refuses** (`tools/release_check.py`), before anyone is asked to approve:
- a repo that isn't in `ci/projects.json`;
- a run that isn't that repo's `release.yml`;
- a run that wasn't a push to `main`;
- a run that didn't succeed;
- a run that **isn't the newest release build of `main`**: runs that built nothing (the
  version was already published) don't count, but a newer release build makes an older one
  unsignable, so
  an old release can't be replayed (and the server refuses any version that isn't newer);
- a missing or expired artifact;
- a `build-info.json` that disagrees with GitHub's own record;
- images not named **`<Name>-factory-<version>.bin`** and **`<Name>-Launcher-<version>.bin`**
  (`docs/MANIFEST.md`, "Image file names"). `<Name>` is the repo's `name` in `ci/projects.json`.

The chip and board in the manifest come from `ci/projects.json`, never from the build.

**What the approver sees:** the check job's summary, with project, version, commit, build run, and
both images' sizes and sha256s. Approving signs exactly those two files.

## One-time setup (done once per installation, by Aaron)

**`sign.yml` has to be on `main`.** GitHub runs a manually started workflow from the branch you
name with `--ref`. Every environment here only allows `main`, so this repo's `develop` must be
merged to `main` before the first signing, and again whenever `sign.yml`, `tools/` or `keys/`
change.

PlonkFlash's three environments, all limited to the `main` branch:

| Environment | Secret | What it's for |
|---|---|---|
| `check` | `FIRMWARE_READ_TOKEN` | Reads the firmware repos' runs and artifacts. **Actions: read** only. |
| `release` | `PLONK_RELEASE_SIGNING_KEY` | The release key (`docs/KEYS.md`). Required reviewer: Aaron. |
| `publish` | `PLONKFLASH_PUBLISH_TOKEN` | Lets the publish job upload. grendle has the same token in `secret.env`. |

### `check` and `FIRMWARE_READ_TOKEN`

1. **The token:** GitHub (as plonklab) → Settings → Developer settings → Fine-grained tokens →
   Generate.
   - Name: `plonkflash-sign-check`. Resource owner: **PlonkWorks**.
   - Repository access: only the **firmware repos that release** (today: PlonkWave).
   - Permissions: **Actions: Read-only** (Metadata: read is added automatically). Nothing else.
   - Expiry: 1 year. Put a reminder in for renewing it.
2. **The environment:** PlonkFlash → Settings → Environments → New environment → `check` →
   Deployment branches: **Selected branches → `main`**. No reviewers.
3. **The secret:** in `check`, add `FIRMWARE_READ_TOKEN` and paste the token.

If leaked, this token can read firmware build logs and artifacts. The images are public on the
site anyway.

### `PLONKFLASH_PUBLISH_TOKEN` (GitHub and grendle)

The same random token goes in two places, and its value is never shown on screen. Run this in
**your own terminal on Odin** (grendle's `sudo` asks for your password):

```bash
umask 077
TOKEN_FILE=$(mktemp)
printf 'PLONKFLASH_PUBLISH_TOKEN=%s\n' "$(openssl rand -hex 32)" > "$TOKEN_FILE"

# 1. GitHub: the "publish" environment's secret (read from stdin, never on screen)
cut -d= -f2 "$TOKEN_FILE" | GH_TOKEN=$(gh auth token -u plonklab) \
    gh secret set PLONKFLASH_PUBLISH_TOKEN --env publish -R PlonkWorks/PlonkFlash

# 2. grendle: root-only secret.env, then recreate the app so it reads it
scp -q "$TOKEN_FILE" grendle:pf-secret.env
ssh -t grendle 'sudo install -m 600 -o root -g root ~/pf-secret.env /home/plonk/apps/plonkflash/secret.env \
    && rm ~/pf-secret.env && cd ~/apps/plonkflash && sudo docker compose up -d --force-recreate'

rm -f "$TOKEN_FILE"
```

Check it took: `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://flash.plonklab.com/api/v1/publish`
answers **401** (a token is configured, and you didn't send it). **503** means the app didn't read it.

**Rotating it** is the same commands. Both places get the new token at once.

## Projects whose app carries an ESP-IDF signature

Some apps check every update's ESP-IDF signature themselves (`CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT`,
e.g. PlonkAdventure). Without secure boot, such an app trusts **only the key that signed itself**, so
the image the flasher installs must carry that signature too, or the board refuses every later
update (docs/PLAN.md, Update 4). PlonkFlash's sign job adds it.

**What the release workflow uploads** (artifact `release`), instead of a factory image:

| File | What |
|---|---|
| `<Name>-Launcher-<version>.bin` | the app, built **unsigned** (`CONFIG_SECURE_BOOT_BUILD_SIGNED_BINARIES=n` in a CI-only overlay) |
| `parts/bootloader.bin`, `parts/partition-table.bin`, `parts/ota_data_initial.bin` | the build's other images |
| `layout.json` | where each goes, from the build's `flash_args`: `{"parts": [{"offset": "0x2000", "file": "bootloader.bin"}, …, {"offset": "0x20000", "file": "APP"}]}` |
| `build-info.json` | as for any project |

**No** `<Name>-factory-<version>.bin`: the check job refuses one, because PlonkFlash builds it.

**What happens:**
1. **check** (no keys) stages the build. The approver's table shows the **unsigned** app's and every
   part's sha256, the layout, and which key will sign.
2. **sign** (Aaron approves) runs `release_check.py finish`. It signs the app with the project's key
   (`tools/esp_app_sign.py`, Espressif's V2 format, checked against the **committed** public key),
   builds the factory image around it (it must end before `keep_clear_from`, e.g. PlonkAdventure's
   `nvs` + `creds` at `0x630000`), then writes the manifest. It adds a second table with the final
   files' sha256s. Then the manifest is signed as for any project.

**Setup per project:**
- `ci/projects.json`: `"app_signing": {"scheme": "esp-idf-v2", "pubkey": "keys/apps/<project>.pub.pem",
  "key_var": "<SECRET_NAME>", "keep_clear_from": "0x630000"}`
- its public key committed at that path (the same as the firmware repo's)
- the private key as `<SECRET_NAME>` in PlonkFlash's **`release`** environment
- **one line in `sign.yml`**, in the app-signing step's `env:`, naming that secret **statically**.
  Never `secrets[<computed name>]`: GitHub hands a job that looks a secret up by a computed name
  EVERY secret it can see (CodeQL `actions/excessive-secrets-exposure`, caught on PR #24).

## Private projects: the release gate's status token

A release gate builds a version only if it isn't published yet. For a public project it asks the
public manifest URL. A **private** project answers that with 404 to anyone without a grant (step
4c), so its gate asks with a **status token** instead:

```bash
# on grendle: one token per private project, shown ONCE
sudo docker exec plonkflash python -m app.admin token add --project plonkadventure \
    --note "PlonkAdventure-client secret PLONKFLASH_STATUS_TOKEN"
```

It goes in the firmware repo as the Actions secret **`PLONKFLASH_STATUS_TOKEN`**. The gate sends
`GET /api/v1/status/<project>/<version>` with `Authorization: Bearer <token>`:

| Answer | Means |
|---|---|
| 200 | published: nothing to build |
| 404 | not published yet: build |
| 401 | no token, a wrong or revoked one, or one for another project. Fix the token, don't build. |

The token can do nothing else: no files, no pages, no publishing. Leaked, it tells someone which
versions of that one project are out. `token list` shows them all, and `token revoke --id N` ends one.

## Adding a firmware repo

That's the onboarding skill (step 4e): [`docs/onboarding-skill/SKILL.md`](onboarding-skill/SKILL.md), installed as Kate's
`plonkflash-onboarding` skill (the two are kept identical; edit here, then copy). In short:
- the repo gets a `release.yml` like PlonkWave's, whose artifact holds
  `<Name>-factory-<version>.bin`, `<Name>-Launcher-<version>.bin` and `build-info.json`;
- and PlonkWave's `tools/release_gate.sh`: build whenever `VERSION` **isn't published yet**
  (manifest URL answers 404), never once it is (200), and fail on anything else. Every merge to
  `main` then rebuilds an unpublished version, so a fix that lands after the release merge
  still makes it into what's signed. (The older rule, "build when `VERSION` changed in this
  push", stranded PlonkWave 1.0.2 on 2026-11-29.);
- it gets an entry in `ci/projects.json` (with its `name`, the project id with capitals) and a
  `choice` option in `sign.yml`;
- the project is registered on the server (`plonkflash-admin project add`);
- `FIRMWARE_READ_TOKEN` gets access to that repo.
- `tests/test_projects_json.py` checks that projects.json, `sign.yml` and `keys/` agree: run it.
  It fails if a repo is missing from `sign.yml`'s choices, if an app-signing project's key isn't
  named statically in `sign.yml`, or if its public key isn't committed and recorded.
