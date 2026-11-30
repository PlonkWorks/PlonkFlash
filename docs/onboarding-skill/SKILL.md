---
name: plonkflash-onboarding
description: Put a PlonkWorks firmware repo on PlonkFlash (flash.plonklab.com), the signed web flasher - its release workflow, the release gate, the "🔏 Sign" reminder, the PlonkFlash projects.json/sign.yml/keys entries, the grendle registration, the GitHub secrets, the first release and the checks after it. For an established repo or a fresh one; PlatformIO or ESP-IDF; public or private; with or without an app that checks its updates' ESP-IDF signature (PlonkAdventure). Use whenever a firmware project should be flashable from flash.plonklab.com, or when its release pipeline breaks ("put X on the flasher", "onboard X to PlonkFlash", "release X", "the Sign issue didn't appear", "sign.yml refused"). Step 4e of the PlonkFlash 2 plan.
---

# Putting a firmware repo on PlonkFlash

PlonkFlash (`PlonkWorks/PlonkFlash`, public) is one signed home for PlonkWorks firmware: the web
flasher at **flash.plonklab.com**, served from grendle. A firmware repo **builds**; PlonkFlash
**signs** (after Aaron approves) and **publishes**. No firmware repo ever holds a key.

Proven end to end with two very different repos, so copy from whichever matches:

| Reference | Visibility on the site | Build | App signature | Where the pieces are |
|---|---|---|---|---|
| **PlonkWave** | public | PlatformIO | no | `.github/workflows/release.yml`, `tools/release_gate.sh`, `tools/package_release.sh` |
| **PlonkAdventure-client** | **private** | **ESP-IDF 6.0.2** | **yes** (its app checks every update) | `.github/workflows/release.yml`, `firmware/sdkconfig.ci`, `firmware/tools/ci_release_gate.sh`, `firmware/tools/ci_package.sh` |

The design and the why: PlonkFlash `docs/PLAN.md` (Updates 1-4), `docs/RELEASING.md`, `docs/MANIFEST.md`,
`docs/ACCOUNTS.md`. Read RELEASING.md before starting: it's the contract, this skill is the route.

**House rules that apply all the way through:** a branch + a PR for every change, and **Aaron
merges** (never me, never into main/develop). Aaron runs anything on grendle with sudo, sets every
secret, and starts every signing. Never write a secret's value anywhere, and never put one on a
command line.

---

## 1. Decide four things first (and write them in the PR)

| Question | Choices | What changes |
|---|---|---|
| **Visibility** | public / **private** (only accounts Aaron grants, PlonkFlash `docs/ACCOUNTS.md`) | private needs a **status token** for the release gate (section 3) |
| **Build system** | PlatformIO / ESP-IDF | how the parts and the factory image are made |
| **Does the app check its updates' ESP-IDF signature?** (`CONFIG_SECURE_SIGNED_ON_UPDATE_NO_SECURE_BOOT`, or secure boot) | no / **yes** | **yes** = PlonkFlash must sign the app too (section 4). Without secure boot, an app trusts ONLY the key that signed itself (IDF 6.0.2 `secure_boot_signatures_app.c`): an unsigned flasher image = a board that refuses every later update. |
| **What must a flash never erase?** | the offset where the board's own data starts | the factory image must END before it: PlonkWave NVS at `0x650000`, PlonkAdventure `nvs` + `creds` at `0x630000`. Put data partitions PAST the app slots; if they aren't, that's a partition-table change (a USB flash, the save is lost) to agree with Aaron first. |

Also fix the **names**: the project id (`a-z 0-9 -`, e.g. `plonkadventure`), the display name =
the id with capitals (`PlonkAdventure`), the **chip** (`ESP32-C5`) and the **board** id
(`plonkscanv2`). Images are ALWAYS `<Name>-factory-<v>.bin` and `<Name>-Launcher-<v>.bin`.

## 2. The firmware repo (my PR into its develop)

Fresh repo? Do the `new-project-setup` skill first (main/develop, ruleset), then come back.

1. **The version** must be one plain `MAJOR.MINOR.PATCH` the gate can read: `./VERSION` (PlonkWave)
   or `PROJECT_VER` in `firmware/CMakeLists.txt` (PlonkAdventure). One source, also what the
   device reports.
2. **The release gate**: build only if the version is **not yet published**, never "did VERSION
   change in this push" (that stranded PlonkWave 1.0.2: see memory `fix-the-process-not-the-symptom`).
   200 skip · 404 build · anything else FAIL, never guess.
   - public → copy PlonkWave `tools/release_gate.sh` (asks the public manifest URL)
   - private → copy PlonkAdventure `firmware/tools/ci_release_gate.sh` (asks `/api/v1/status/...`
     with the status token, sent on curl's **stdin**, never on a command line)
3. **The build**, with **no secrets**, pinned (actions by commit SHA, containers by **digest**,
   tools by version), no cache:
   - PlatformIO: `pio run` + `package_release.sh` (merge the factory image; `--flash_mode keep`
     etc., NEVER force a mode: PlonkWave once boot-looped from a forced `qio`; it checks the image
     ends before NVS and refuses bench builds)
   - ESP-IDF: in `espressif/idf:vX.Y.Z@sha256:...` (get the digest from the registry), its own
     build dir and sdkconfig, `SDKCONFIG_DEFAULTS="sdkconfig.defaults;...;sdkconfig.ci"`.
     Source `$IDF_PATH/export.sh` in each step (GitHub's `container:` skips the image's entrypoint).
4. **The artifact** `release` (retention 14 days) + `build-info.json`
   `{project, version, commit: GITHUB_SHA, run_id: GITHUB_RUN_ID, notes}` (notes from an optional
   `RELEASE_NOTES` file, max 1000 chars):
   - no app signature: `<Name>-factory-<v>.bin` + `<Name>-Launcher-<v>.bin`
   - **app signature**: `<Name>-Launcher-<v>.bin` built **UNSIGNED** (`CONFIG_SECURE_BOOT_BUILD_SIGNED_BINARIES=n`
     in a CI-only overlay; update checking stays on), `parts/` (bootloader.bin, partition-table.bin,
     ota_data_initial.bin), `layout.json` from the build's `flash_args`, and **NO factory image**
     (PlonkFlash builds it, and refuses a build that ships one). Copy `ci_package.sh`: it also
     checks the version inside the image and the server the image talks to.
   - ESP-IDF **without** an app signature: not done yet. Merge a factory image from `flash_args`
     with `esptool merge-bin --flash-mode keep ...` and prove it the same way (section 7) before
     claiming it works.
5. **The "🔏 Sign" reminder** job: copy either release.yml's `remind` job and change the repo name
   in the command. It closes an older open issue for the same version (only the newest build of
   main can be signed).
6. **README**: a short "on the web flasher" section (see PlonkAdventure `firmware/README.md`).

**Test before pushing** (and say what you tested in the PR):
- `actionlint` (`docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:1.7.7 -color=false .github/workflows/release.yml`)
- the build + package steps from a **clean `git archive`** (no git-ignored files, no caches) in the
  **pinned** container/toolchain, exactly the workflow's commands
- the gate: no token / bad token refuse (against live grendle); published → skip, unpublished →
  build (a local PlonkFlash: `uvicorn --factory app.main:create_app`, `project add`, `token add`,
  publish a test release signed with a throwaway key; `PLONKFLASH_SERVER=http://127.0.0.1:PORT`)
- app-signed: run that clean artifact through PlonkFlash's real `release_check.stage_app_signing`
  + `finish_app_signing` (a temp projects.json) with the real key on Odin, then `espsecure
  verify-signature --version 2` and check the factory image holds the app and ends in time

Merging this PR is safe before the rest is set up: the workflow only runs on a push to main, and
the gate fails loudly without its token.

## 3. PlonkFlash (my PR into its develop)

- `ci/projects.json`: `{project, name, chip, board, workflow: ".github/workflows/release.yml", artifact: "release"}`
  - app-signed: `"app_signing": {"scheme": "esp-idf-v2", "pubkey": "keys/apps/<project>.pub.pem",
    "key_var": "<SECRET_NAME>", "keep_clear_from": "0x630000"}`
- `.github/workflows/sign.yml`: add the repo to the `repo` input's `options`
- app-signed, also:
  - commit the public key at `keys/apps/<project>.pub.pem`, byte-identical to the firmware repo's
    (`cmp`), and its fingerprint (`tools/plonk-release fingerprint`) in `keys/README.md`
  - in sign.yml's app-signing step, add `<SECRET_NAME>` **statically** to `APP_SIGNING_KEY:`
    (`... == '<SECRET_NAME>' && secrets.<SECRET_NAME> || ...`). **NEVER `secrets[<computed>]`**:
    GitHub then hands the job EVERY secret it can see (CodeQL caught it on PR #24).
- `.venv/bin/python -m pytest -q` must pass; `tests/test_projects_json.py` is the guard that these
  places agree. `actionlint` sign.yml.
- No grendle deploy unless something under `server/` changed.

## 4. Aaron's part (give him exact commands, in the PR, at the END of the message)

1. **grendle** (`A="sudo docker exec plonkflash python -m app.admin"`):
   `$A project add --id <id> --name <Name> --chip <CHIP> --board <board> --description "..." [--private]`
   and for a private project `$A token add --project <id> --note "<Repo> secret PLONKFLASH_STATUS_TOKEN"`
   (printed ONCE).
2. **GitHub:**
   - private: firmware repo → Actions secret `PLONKFLASH_STATUS_TOKEN`
   - app-signed: PlonkFlash environment **release** → `<SECRET_NAME>`, straight from the key file:
     `GH_TOKEN=$(gh auth token -u plonklab) gh secret set <SECRET_NAME> --env release -R PlonkWorks/PlonkFlash < <keyfile>`
   - his fine-grained token `plonkflash-sign-check` (PlonkFlash's `FIRMWARE_READ_TOKEN`): add the repo (Actions: read)
3. **PlonkFlash develop → main** whenever sign.yml / tools / projects.json / keys changed (signing
   runs `--ref main`). Then **verify** main really has it:
   `git show origin/main:.github/workflows/sign.yml | grep options:` (once he thought he had merged
   and hadn't: check, don't assume).

I can see PlonkFlash's environment secret NAMES (`gh api repos/PlonkWorks/PlonkFlash/environments/release/secrets`),
not a firmware repo's secrets (403): the first gate run proves the token.

## 5. The first release

1. Firmware repo develop → main (I open the PR, Aaron merges), with the new version.
2. Watch `release.yml`: gate says *"isn't published yet: building it"* (that also proves the token
   and the registration), build ✓, the "🔏 Sign" issue is open and assigned to plonklab.
3. Aaron runs the command from the issue (`GH_TOKEN=$(gh auth token -u plonklab) gh workflow run
   sign.yml -R PlonkWorks/PlonkFlash --ref main -f repo=<Repo> -f run_id=<id>`: the bot can't start
   workflows), reads the check job's table, approves **sign**.
4. **Verify independently**, not from the pipeline's own verdicts:
   - `gh run download <sign run> -R PlonkWorks/PlonkFlash -n signed`
   - `openssl dgst -sha256 -verify keys/release-current.pub.pem -signature manifest.sig manifest.json`
   - both images' size + sha256 against the manifest
   - app-signed: `espsecure verify-signature --version 2 --keyfile <game pubkey>` on the Launcher,
     the factory image holds it at the app offset and ends before `keep_clear_from`
   - the site: public → `/p/<id>`, webflash.json, a download; **private → logged out, every URL
     404 and `/api/v1/status/...` 401, the front page never names it**
5. Close the Sign issue with that evidence.

## 6. The bench (ask before every flash)

- Unplug every board but the one to flash: in Chrome's port picker, same-model boards look alike.
- Flash from the site, logged in for a private project. XIAO C5: download mode first (hold **B**,
  tap **R**, release **B**), tap **R** after. Leave "erase" unticked (it would wipe the board's data).
- It boots the new version and keeps its data (PlonkAdventure: syncs, check grendle's game DB read-only).
- App-signed: the real proof is the NEXT update. A flasher-installed board must accept a real OTA
  of a newer version signed with the same key.

## 7. Gotchas that already cost time (don't repeat them)

| Gotcha | What to do |
|---|---|
| A green "CodeQL" check doesn't mean no alerts | after EVERY push: `gh api ".../code-scanning/alerts?ref=refs/pull/N/head&state=open" --jq length` must be 0, and an analysis must exist for the head commit (a base change doesn't start one) |
| A stacked PR merged into its base's already-merged branch | stacked PR = **draft** until the lower one lands, then retarget to develop |
| A test environment nicer than the box | grendle's /home/plonk is 700; test with the real modes, real docker, and first prove the test fails on the broken version |
| "Already signed" decided from one byte | check a V2 block by magic + version + CRC32 |
| Only the newest release build of main can be signed | a merge while waiting rebuilds; sign the newest run (the new Sign issue) |
| The sign run refuses the repo | `sign.yml` on **main** doesn't list it yet: PlonkFlash develop → main |
| An artifact expired (14 days) | re-run the firmware release workflow, sign the new run |
