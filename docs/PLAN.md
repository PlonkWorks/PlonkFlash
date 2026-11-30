# PlonkFlash 2: one home for flashing and updating PlonkWorks firmware

*Plan, 2026-11-28. Author: Kate, for Aaron. Status: **approved 2026-11-28**. Phase 1 (grendle) done the same day.*

> ## Update, 2026-11-28: GitHub, and central signing in PlonkFlash
>
> Two decisions made after this plan was approved. **Where the sections below disagree, this
> update wins.** It replaces the per-repo signing in sections 1 (Signing row), 2, 3 (last two
> rows), 4 and 6, and the signing parts of Phases 2 and 5.
>
> **1. Everything is on GitHub** (PlonkWorks org, Team plan). CI is GitHub Actions; "Aaron
> merges" is enforced by a ruleset on `main` and `develop`, and Kate works as `kate-plonkbot`,
> which can't merge. The old fork no longer needs renaming (different host and folder). Every
> repo is treated as if it could go public.
>
> **2. Releases are signed in one place: this repo.** Firmware repos build; PlonkFlash signs.
>
> ```
>  PlonkWave (firmware, private)          PlonkFlash (public)                              grendle
>  ┌────────────────────────────┐  you    ┌───────────────────────────────────────────┐
>  │ merge develop → main        │  run:   │ check   (no secrets)                       │
>  │ release.yml: build only     │  gh     │   built on main? by release.yml? at the    │
>  │   → firmware.bin, factory.bin│ workflow│   current main commit? → manifest + hashes │
>  │ files issue "🔏 Sign …"     ├──run──▶ │ sign    environment "release", main only:  │
>  │   with the exact command    │  sign   │   ⏸ waits for Aaron's approval, then signs │
>  └────────────────────────────┘         │ publish environment "publish", main only   ├─▶ upload
>                                         └───────────────────────────────────────────┘
> ```
>
> | Piece | How |
> |---|---|
> | **The private key** | One copy, a secret in PlonkFlash's **`release`** environment: `main` only, **Aaron as required reviewer** (PlonkFlash is public, so reviewers are available), admin bypass off. Offline backup in Aaron's password manager, as before. |
> | **Starting a signing** | **Aaron, by hand**: `GH_TOKEN=$(gh auth token -u plonklab) gh workflow run sign.yml -R PlonkWorks/PlonkFlash --ref main -f repo=PlonkWave -f run_id=<id>`. No trigger token exists anywhere. |
> | **The reminder** | The firmware repo's release workflow opens an issue "🔏 Sign PlonkWave x.y.z" with that exact command, so GitHub notifies Aaron. Kate also reminds him after every release merge, and closes the issue once the release is live. |
> | **Provenance check** (before anyone is asked to approve) | Through GitHub's API, the `check` job refuses anything that isn't: an allowed repo, branch `main`, a `push` event, the workflow `.github/workflows/release.yml`, and a successful run at the commit that is `main` *now*. It then shows project, version, commit and sha256s in the run summary. Those are what Aaron approves, and the `sign` job checks the hashes again. |
> | **Reading the build** | `FIRMWARE_READ_TOKEN` in PlonkFlash: fine-grained, **Actions: read** on the releasing repos only. Leaked, it exposes firmware images, which are public over OTA anyway. |
> | **The sign job** | Shell + `openssl` only: no third-party code, **no cache** (a `main` run can restore caches made on `develop`, where third-party code runs), actions pinned to commit SHAs. It verifies its own signature against the **committed** public key. |
> | **Publishing** | The publish token sits in a **`publish`** environment (`main` only, no reviewer). grendle checks the signature before storing anything. |
> | **Aaron's account** | It's the root of trust (admin + reviewer). Use 2FA with a hardware key. |
>
> **What this buys:**
> - one copy of the key instead of one per project;
> - firmware repos hold no key, so a bad dependency or PR there can at most *ask* for a signature;
> - the build runs in a different repo from the signer;
> - Aaron approves every signing;
> - workflows on branches can never reach the key.
>
> **Unchanged:** grendle never holds the key, devices check every signature and refuse older
> versions, and the manifest format is the same.
>
> **Accepted, and parked:** one key still covers every project. Per-project keys would contain a
> signer compromise, but there would be more keys to manage, so that's a later decision.

> ## Update 2, 2026-11-29: the web flasher first
>
> Aaron: *"I want the primary distribution method of my firmware to be fully functional first
> before we start digging into OTA."* OTA pauses after Phase 3a (PlonkOTA's pure core, done).
> **This order replaces section 10's from Phase 4 on:**
>
> | Step | What | Done when |
> |---|---|---|
> | **4a · Server** | FastAPI + SQLite: project pages, the Flash button (esp-web-tools served from grendle, not a CDN), the publish API that checks the signature before storing anything, `/files`, `/healthz`; Docker behind grendle's Caddy | A CoreS3 flashes from `flash.plonklab.com` |
> | **4b · Releases** | PlonkWave's `release.yml` (build only + the reminder issue) and PlonkFlash's `sign.yml` (check → Aaron's approval → sign → publish) | A PlonkWave version bump merged to `main` ends as a signed release on the site |
> | **4c · Accounts** (was Phase 6) | Invites, login, TOTP for the admin, per-user grants for private projects, CSRF, the fail2ban jail | A friend's account sees exactly its granted project, and gets 403 on everything else |
> | **4d · Live for real** (from Phase 7) | Nightly backup pulled by Hermod, `/healthz` and certificate alerts through ntfy | The old `flash.plonk.lab` could be retired |
> | **4e · Onboarding skill** | A skill for adding a firmware repo to PlonkFlash, for both an **established** repo and a **fresh** one: release workflow, project entry, the "Sign" reminder | Adding a second project is following the skill, nothing more |
> | *then OTA* | 3b device glue, 3c bench tests, Phase 5 (PlonkWave over the air), the fleet half of Phase 7, Phase 8 | as written below |
>
> - **"Fully functional" includes 4c:** accounts and private projects come before OTA resumes.
>   The public flasher goes live after 4b, so it's usable sooner.
> - **Launch scope: PlonkWave only.** Other projects join through the 4e skill.
> - **Signing stays on the USB path too.** The site only ever serves releases signed by the
>   release key, through the same pipeline OTA will use later.

> ## Update 3, 2026-11-30: step 4c decisions
>
> Aaron's calls before 4c was built (details: [`ACCOUNTS.md`](ACCOUNTS.md)):
>
> | Question | Decision |
> |---|---|
> | Managing people | **Web admin pages** (invites, grants, visibility) behind the admin login + TOTP, **plus** the command-line tool on grendle for the first admin and for lockouts |
> | A private project's files, without a grant | **All gated**: pages, factory **and** Launcher image, `/ota/` manifests. This replaces section 3's "a private project's OTA image URL is public" until OTA resumes; it's decided again then. PlonkAdventure doesn't mind: its game server does its updates. |
> | Setting up TOTP | A **QR code** (the `segno` library, inline SVG). TOTP itself is RFC 6238 in the standard library. |
>
> The Phase 4 spike is answered by reading the vendored code: esp-web-tools downloads with a
> plain `fetch()`, which sends the login cookie on same-site requests, so a private project
> flashes with no changes to the flasher. 4c ships as two PRs: accounts (pages, CLI, the gate),
> then the web admin pages. The fail2ban jail follows in plonklab-ops.


> ## Update 4, 2026-11-30: step 4e, with PlonkAdventure as the first project
>
> Aaron moved **4e before 4d**, and the onboarding skill is written by onboarding a real repo:
> **PlonkAdventure** (`PlonkAdventure-client`, private, ESP-IDF 6.0.2, ESP32-C5, PlonkScanV2
> Rev 1 and Rev 2 with one image). PlonkWave (PlatformIO) stays the second reference, so the skill
> covers both build systems.
>
> **What PlonkAdventure needs that PlonkWave didn't** (all checked in the code, 2026-11-30):
>
> | Need | Why |
> |---|---|
> | Its app is **signed with the game's ESP-IDF key** (Secure Boot V2 format, no secure boot) | IDF 6.0.2 without secure boot trusts only the key that signed the **running** app (`secure_boot_signatures_app.c`). An unsigned app from the flasher would refuse every later update from the game server. |
> | A **private** project's release gate | `release_gate.sh` asks the public manifest URL, and a private project answers 404 to strangers (4c), so the gate could never see "already published". |
> | `sign.yml`'s "It's live" step | It reads `webflash.json` anonymously: the same 404. |
> | The version lives in `firmware/CMakeLists.txt` (`PROJECT_VER`) | Not in `./VERSION`. |
>
> **Aaron's decisions:**
>
> 1. **PlonkFlash signs both.** The game repo's CI builds the app **unsigned**
>    (`CONFIG_SECURE_BOOT_BUILD_SIGNED_BINARIES=n` in a CI-only overlay; update checking stays
>    on). The `sign` job, which Aaron approves anyway, adds the ESP-IDF V2 signature with the
>    game key, puts the factory image back together around the signed app, then signs the
>    manifest as today. The game key becomes a second secret in the **`release`** environment.
>    The job still runs only stdlib Python + openssl: a V2 block is SHA-256 + ECDSA P-256 +
>    `struct.pack` + CRC32. The **Launcher** image is then exactly what the game server can
>    serve over OTA.
> 2. **A per-project status token** for private gates. `plonkflash-admin` issues a read-only
>    token for one project. It can only ask "is version X of this project published?"
>    (`GET /api/v1/status/<project>/<version>`). The server keeps its hash, and the firmware repo
>    keeps it as a secret. Strangers learn nothing about private projects.
> 3. "It's live" reads the **publish answer** (it already says what was stored) instead of
>    `webflash.json`.
>
> **The work, in order** (each a PR; Aaron merges):
>
> | # | Repo | What |
> |---|---|---|
> | 1 | PlonkFlash | Status tokens: schema **v3**, `token add/list/revoke` in the CLI, the status endpoint, tests |
> | 2 | PlonkFlash | App signing in `sign.yml` for projects whose `ci/projects.json` entry says `"app_signing": "esp-idf-v2"`: the artifact carries the parts and their offsets, `tools/esp_app_sign.py` signs and re-merges, "It's live" from the publish answer. Tests cross-check every signature with `espsecure` (test-only, pinned). |
> | 3 | PlonkAdventure-client | `release.yml` (pinned `espressif/idf:v6.0.2` image, prod server, unsigned app), the private gate, the "🔏 Sign" reminder, release names `PlonkAdventure-factory-<v>.bin` / `-Launcher-<v>.bin` |
> | 4 | PlonkFlash + grendle | `ci/projects.json` + the `sign.yml` choice; `project add --id plonkadventure --private --chip ESP32-C5 --board plonkscanv2`; a status token (pin bump in plonklab-ops for #1 and #2) |
> | 5 | Aaron (GitHub) | `FIRMWARE_READ_TOKEN` gets PlonkAdventure-client; the game key goes in the `release` environment; the status token goes in the game repo's secrets |
> | 6 | bench | A first release, signed, on the flasher. Flashed to the **Rev 1 dev board**, it must take a game-server OTA (proof the signature is right on metal) and keep its `creds` partition |
> | 7 | Kate's skill | `plonkflash-onboarding`: established and fresh repos, PlatformIO and ESP-IDF, public and private, written from 1-6 |
>
> **Flashing keeps the board's credentials.** The factory image ends inside `ota_0`, and `nvs` +
> `creds` sit at `0x630000`+, so a USB flash leaves the token and Wi-Fi alone. Ticking "erase" wipes
> them, so the board needs `provision.sh` again. The project page says so. A brand-new board
> still needs Aaron's `provision.sh` before it can sync (token over USB, Track A decision).

---

## 0. Context: why we're doing this

Today, PlonkWorks firmware reaches a board one way: **USB**, through **PlonkFlash** at `flash.plonk.lab`. That page lives on Hermod and only works on the home LAN. Once a board leaves the bench, its firmware is frozen until someone plugs it back into a computer.

We want three things:

1. **Flash from anywhere.** A public web flasher at `flash.plonklab.com` that friends can use too.
2. **Update over the air.** Boards in the field check for new firmware, download it, verify it, and install it themselves.
3. **One library for every project.** Adding OTA to a project should be a dependency and a few lines of code, not a rewrite.

The rule that shapes everything below: **a device only installs firmware Aaron signed.** The server is on the open internet, so we design as if it could be broken into one day. Even then, it must not be able to push its own firmware to anyone's board.

**Test firmware:** PlonkWave (M5Stack CoreS3 internet radio).

---

## 1. Decisions already made

| Topic | Decision |
|---|---|
| Host | DreamHost VPS **Stack 4** (2 vCPU, 4 GB, 75 GB NVMe), **Debian 13**, self-managed with root, named **`grendle`** |
| Addresses | `208.113.218.18` and `2607:f298:5:119a:f816:3eff:febf:20bf`. DNS is at DreamHost. |
| Hostnames | `flash.plonklab.com` (web flasher), `ota.plonklab.com` (devices), `adventure.plonklab.com` (PlonkAdventure, later) |
| HTTPS | **Caddy** with Let's Encrypt, one certificate per hostname, renewed automatically |
| Server project | **PlonkFlash**, a fresh repo. The current fork becomes `PlonkFlash-legacy` until it's retired. |
| Device library | **PlonkOTA**, a new small-library repo |
| Box setup scripts | **plonklab-ops**, `tools/grendle/` |
| Web flasher access | Public projects for everyone. Private projects only for users Aaron grants, per user and per project. |
| Accounts | Invite-only, multiple users, Aaron is admin. **TOTP on the admin account.** |
| OTA | Devices **pull**. Image URLs are public, and the signature protects them. |
| Owner control | Every board can **opt out of automatic updates and of telemetry**, and can always **check by hand, then choose** whether to install |
| Signing | **ECDSA P-256**, done **by CI**. The private key is a Forgejo **repo** secret, used only in a separate sign job. |
| Who runs box scripts | Kate writes and stages them, **Aaron runs them** with sudo |

---

## 2. The big picture

```
  ┌──────────────────────── Home lab (LAN) ────────────────────────┐
  │                                                                 │
  │   Forgejo (Hermod)                                              │
  │   ┌─────────────────────────────────────────────┐               │
  │   │ release.yml, on merge to main, 3 JOBS:       │               │
  │   │  1. build      (runs repo code, NO secrets)  │               │
  │   │  2. sign       (fresh container, signing key,│               │
  │   │                 only openssl)                │               │
  │   │  3. publish    (fresh container, token,      │               │
  │   │                 only curl)                   │               │
  │   └─────────────────────┬───────────────────────┘               │
  │                         │ HTTPS upload (outbound)               │
  └─────────────────────────┼───────────────────────────────────────┘
                            ▼
  ┌──────────────── grendle (DreamHost VPS, public) ────────────────┐
  │  ufw: only 22, 80, 443 open                                      │
  │                                                                  │
  │  Caddy ── flash.plonklab.com ──┐                                 │
  │  (TLS)    ota.plonklab.com ────┼──▶ PlonkFlash app (FastAPI)      │
  │           adventure.… (later) ─┘    ├─ web flasher pages          │
  │                                     ├─ accounts + grants          │
  │                                     ├─ OTA manifests + images     │
  │                                     └─ SQLite + files on disk     │
  └───────────────┬───────────────────────────────┬──────────────────┘
                  │ HTTPS                          │ HTTPS
                  ▼                                ▼
     ┌──────────────────────────┐     ┌───────────────────────────────┐
     │ Browser (Chrome / Edge)  │     │ ESP32 in the field             │
     │ log in, pick a project,  │     │ PlonkOTA library:              │
     │ flash over USB (WebSerial)│     │ check → verify → download →   │
     │ factory image at 0x0     │     │ install → reboot → confirm     │
     └──────────────────────────┘     └───────────────────────────────┘
```

**Four pieces, four homes:**

| Piece | What it is | Lives in |
|---|---|---|
| **grendle** | The server: hardening, Docker, firewall, Caddy | `plonklab-ops/tools/grendle/` |
| **PlonkFlash** | The web app: flasher, accounts, OTA, publish API | new repo `PlonkWorks/PlonkFlash` |
| **PlonkOTA** | The device library (Arduino + ESP-IDF) | new repo `PlonkWorks/PlonkOTA` |
| **Release pipeline** | Build, sign and publish jobs that each project copies | PlonkFlash `ci/` plus each project's `release.yml` |

---

## 3. Trust model: what each attacker could actually do

This table is the reason for the design. Every row has been thought through.

| If an attacker gets… | They can | They **cannot** |
|---|---|---|
| **The publish token** | Try to upload files | Publish anything: the server checks the signature before accepting a release |
| **Full control of grendle** | Take the site down, serve old releases, **serve bad images to the USB web flasher** (see the note below) | Make any device accept new firmware over OTA: no signing key on the box |
| **A friend's account** | Download the private projects that friend was granted | See anything else |
| **Aaron's admin account** (would also need the TOTP code) | Change grants, channels and pins between **already-signed** releases | Upload or sign firmware: the admin UI has no upload at all, only CI publishes |
| **The signing key** | Sign firmware that devices would install | See section 6 for rotation; the key never leaves Forgejo + Aaron's password manager |
| **A compromised build dependency** (a poisoned PlatformIO library) | Put bad code *into* a build that then gets signed honestly | Nothing stops this; a signature proves who released a build, not that it's safe. We limit it by pinning every dependency to an exact tag (PlonkWave already does) and reading the diff on every bump. |
| **Push access to a repo that holds the signing secret** | Read the key from a branch workflow: Forgejo gives secrets to workflows on any branch push | Today only Aaron and Kate can push. The secret is set **per repo** (only repos that release), never org-wide. If that ever feels too loose, switch to Aaron signing by hand; the manifest format doesn't change. |

**The honest gap:** flashing over USB from the browser trusts the server. The page and the image both come from grendle, and a USB flash bypasses any check the old firmware could do. OTA doesn't have this gap, because the device checks the signature itself. We cover the USB path by keeping grendle tightly locked down. Closing it completely would take ESP32 Secure Boot, which is out of scope (it burns eFuses, which is irreversible).

**The server never creates or edits manifests.** For channels and pinning, it only *chooses which already-signed manifest* to hand a device.

**"Private" means private on the web flasher, not over OTA.** A private project's OTA image (`firmware.bin`) is the whole app, and its URL is public (you chose public OTA URLs). Anyone who learns the URL can download it. That's fine for "friends get early PlonkWave". If a project ever needs real secrecy, the parked item "per-device OTA tokens" is the fix.

---

## 4. How a release flows

```
 Aaron bumps VERSION on develop → merges develop → main
        │
        ▼
 [build]    pio run → firmware.bin (OTA image) + factory.bin (merged, for USB)
        │             (package_release.sh, already in PlonkWave)
        ▼
 [sign]     manifest.json written (project, version, chip, sizes, sha256s)
            openssl signs the exact bytes → manifest.sig
            then the step VERIFIES its own signature with the public key
        │
        ▼
 [publish]  POST https://ota.plonklab.com/api/v1/publish
            (manifest, sig, firmware.bin, factory.bin, bearer token)
        │
        ▼
 grendle    checks: token ✓, signature ✓, sha256s ✓, version is new ✓
            stores the files, adds the release, points channel "stable" at it
```

The three stages are **three separate CI jobs, each in a fresh container**. Files pass between them as artifacts.

- **build** runs PlatformIO and third-party code and holds **no secrets**.
- **sign** holds the signing key and runs **only** openssl from a clean image. It checks its own signature against the **committed** public key, not one derived from the secret, so a swapped key can't pass.
- **publish** holds the publish token and runs **only** curl.

**Why separate jobs and not separate steps:** steps of one job share one container. The build step runs dependency code as root, so it could swap `openssl` or `curl`, or plant a `BASH_ENV` script, before a later step uses the secret. PlonkWave's current `release.yml` has this weakness; phase 5 fixes it. Separate jobs start from clean containers, so nothing the build does carries over.

---

## 5. The signed manifest

One small JSON file per release. The signature covers **its exact bytes**, so nothing ever has to re-format the JSON before checking it.

```json
{
  "schema": 1,
  "project": "plonkwave",
  "version": "1.1.0",
  "chip": "ESP32-S3",
  "board": "m5stack-cores3",
  "released": "2026-12-05T21:14:00Z",
  "ota": {
    "url": "https://ota.plonklab.com/files/plonkwave/1.1.0/firmware.bin",
    "size": 2718704,
    "sha256": "9f2c…"
  },
  "factory": {
    "url": "https://flash.plonklab.com/files/plonkwave/1.1.0/factory.bin",
    "size": 2783232,
    "sha256": "41ab…"
  },
  "notes": "Station logos; faster reconnect."
}
```

- **`manifest.sig`** = ECDSA P-256 / SHA-256 in **DER**, exactly what `openssl dgst -sign` writes. `mbedtls_pk_verify` on the device and Python's `cryptography` on the server both read DER directly, so nothing gets converted. (A later browser check would need raw `r‖s`; a few lines of JS can convert it then.)
- **`chip` + `board` both have to match.** Two different S3 boards must never swap firmware.
- **Versions are plain numbers, `x.y.z`.** No `-rc` suffixes, so "newer" is one obvious comparison. CI refuses anything else.
- **The public key is built into the firmware**, with two slots (*current* and *next*) so the key can be rotated without bricking anything (section 6).
- **No downgrades, ever.** A device only installs a version newer than the one it runs. To back out a bad release, ship a new version number. That also makes a replayed old manifest harmless.
- **Accepted limit:** a hacked server could keep serving an *old* manifest, so devices just stop hearing about updates (a "freeze"). That's annoying, not dangerous, and we'd notice it in the fleet view.

---

## 6. Keys

| Key | Where it lives | Used by |
|---|---|---|
| **Release signing key** (P-256 private) | Forgejo **repo secret** `PLONK_RELEASE_SIGNING_KEY`, only on repos that release + offline backup in Aaron's password manager | CI sign job only |
| **Release public key** | Committed in PlonkOTA (and PlonkFlash, for checking at publish time) | Devices, server, CI's self-check |
| **Next public key** | Committed beside it, private half kept offline from day one | Rotation |
| **Publish token** | Forgejo repo secret + grendle's `secret.env` | CI publish job |
| **Test key** (phase 3 bench only) | `PlonkOTA/test/keys/`, clearly named | Bench tests. **A CI guard fails any release build that contains it.** |

**TLS on the device:** use the ESP-IDF **certificate bundle**, which is already on in the Arduino libs (`CONFIG_MBEDTLS_CERTIFICATE_BUNDLE=y`), instead of pinning our own roots. The signature is what protects the firmware. TLS only keeps the download private and fast, so the broader bundle costs nothing. It also rides along with firmware updates when Let's Encrypt adds new roots. Note that devices don't check certificate *expiry* (`MBEDTLS_HAVE_TIME_DATE` is off), and `released` in the manifest is information only, never a security check.

**Rotation, if the key ever leaks:** start signing with the *next* key, which devices already trust. Then ship a release that drops the old key from the firmware. No board has to come back to the bench.

---

## 7. On the device: what PlonkOTA does

### The update, step by step

```
 boot / every 6 h (± random jitter, so the fleet doesn't hit grendle at once)
   │
   ▼
 1. GET manifest.json + manifest.sig        TLS via the IDF certificate bundle
 2. check the signature                     current or next public key   ── fail → stop
 3. check the contents                      project? chip? board? newer version?
                                            not a version that already failed here?
                                            fits the inactive OTA slot?   ── no  → stop
 4. app decides: install now, or ask        (auto, or "Update available" on screen)
    app pauses heavy work                   (PlonkWave stops audio: flash erases stall the cache)
 5. stream firmware.bin → inactive slot     esp_http_client → esp_ota_write, sha256 as it goes
 6. esp_ota_end() passes + sha256 matches?                                 ── no  → stop, old app untouched
 7. ONLY NOW: esp_ota_set_boot_partition → reboot
 8. new app boots PENDING_VERIFY ("on probation")
 9. app's LOCAL self-test (display up, audio starts, settings load)
      pass → mark valid
      fail → mark invalid + reboot → bootloader goes back to the old app
```

**Why our own download loop, not `esp_https_ota`:** I checked the header. `esp_https_ota_finish()` validates the image **and switches the boot partition in the same call**, which is too early for our own sha256 check. The hook that would let us see the bytes on the way through (`DECRYPT_CB`) is off in the Arduino libs. So PlonkOTA does `esp_http_client` → `esp_ota_begin/write/end` → compare the hash → switch the boot partition. Only after all of that does the device commit to the new image.

**Why the self-test is local only:** if "server reachable" were part of it, a Wi-Fi outage or a grendle restart would roll back perfectly good firmware.

**Rollback on Arduino:** checked in the framework. The bootloader already supports it (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y` in the esp32s3 Arduino libs). **But** Arduino marks every new image as valid **before `setup()` even runs** (`esp32-hal-misc.c:320`), unless the app defines `bool verifyRollbackLater() { return true; }`. PlonkOTA provides that override in a source file it makes sure gets linked, because PlatformIO can drop an object file nothing references. Without the override, rollback silently never happens.

**No reinstall loop:** after a rollback, the bad version is still "newer". PlonkOTA asks `esp_ota_get_last_invalid_partition()` which version failed and refuses to install that one again. The next release number gets a fresh try.

**Power cut at any step before 7:** the old app is untouched, because only the *inactive* slot was written. **A crash, hang or failed self-test after 7:** the device goes back to the old app.

### The owner decides: update mode and telemetry

Whoever owns the board decides how it updates and what it reports. Both settings live in NVS, survive updates, and are set from the app's own settings (PlonkWave: settings screen + setup portal).

| Setting | Choice | What the device does |
|---|---|---|
| **Update mode** | **Automatic** | Checks on its schedule and installs at a quiet moment |
| | **Ask first** | Checks on its schedule, shows "Update available", installs only when the owner says yes |
| | **Manual** | **Never contacts the server on its own.** Only "Check for updates" does, and then the owner chooses. |
| **Telemetry** | **On** | Each check sends the random device ID and current version, so the board shows in the fleet view |
| | **Off** | Checks send **neither**. The board doesn't appear in the fleet view. |

- **"Check for updates" works in every mode.** It always shows a result ("Up to date", or "1.2.0 available" plus the notes) with **Install** and **Not now**.
- **Pinning and the beta channel need telemetry on**, because the server can only treat a device differently if it knows which one is asking. With telemetry off, a board gets its built-in channel's current release.
- **Plainly:** with telemetry off, the server still sees the IP address of any request, as any website does. Caddy's access log for `ota.` keeps it for **7 days**, then deletes it.
- **Defaults for a fresh install (Aaron, 2026-11-28): Ask first, telemetry off.** A freshly flashed board reports nothing and installs nothing on its own. The owner turns on telemetry or Automatic in settings.

### Library API (draft)

```cpp
#include <PlonkOTA.h>

PlonkOTA ota({
    .project   = "plonkwave",
    .channel   = "stable",
    .version   = PLONK_FW_VERSION,          // from ./VERSION, passed in as a build flag
    .server    = "https://ota.plonklab.com",
});

void setup() {
    // ... display, audio, settings ...
    ota.confirmIfPending([] { return localSelfTestPassed(); });   // step 9: valid, or roll back now

    // The owner's choices, loaded from the app's settings (saved in NVS)
    ota.setUpdateMode(settings.updateMode);   // Automatic | AskFirst | Manual
    ota.setTelemetry(settings.telemetry);     // false: no device ID, no version sent
}

void loop() {
    // Scheduled checks. checkDue() is always false in Manual mode,
    // so a Manual board never talks to the server unprompted.
    if (ota.checkDue()) {
        PlonkOTA::Update u;
        if (ota.check(u) == PlonkOTA::UpdateAvailable) {
            if (ota.updateMode() == PlonkOTA::Automatic && appIsIdle())
                ota.install(u, onProgress);           // download, verify, switch, reboot
            else
                showUpdateBanner(u);                  // AskFirst: the owner taps Install or Not now
        }
    }
}

// The "Check for updates" button, in every mode.
void onCheckForUpdatesTapped() {
    PlonkOTA::Update u;
    switch (ota.checkNow(u)) {
        case PlonkOTA::UpToDate:        showMessage("Up to date"); break;
        case PlonkOTA::UpdateAvailable: showUpdateDialog(u);       break;  // Install / Not now
        default:                        showMessage(ota.lastErrorText());
    }
}
```

- The core is written against **ESP-IDF APIs** (`esp_http_client`, `esp_ota_ops`, mbedTLS), with a thin Arduino class on top. **Arduino/PlatformIO is the only target we build and test for now**, because that's what PlonkWave uses. Packaging it as an IDF component waits until an IDF project actually needs it.
- Each check sends `X-Plonk-Device` and `X-Plonk-Version`, which gives the server its fleet view. The device ID is **random, made on first boot and stored in NVS**. It's not derived from the MAC, because a hash of a MAC is easy to reverse (Espressif's address prefixes are public).

---

## 8. The PlonkFlash server

### What it is
One **FastAPI** app in Docker behind Caddy, with **server-rendered pages** (Jinja2) and a little plain JavaScript for the flasher. Data lives in **SQLite** plus release files on disk. It's one process with a short, readable stack.

### Reused from today's PlonkFlash receiver
- `receiver/app/store.py`: sha256 check plus atomic `mkstemp` write
- `receiver/app/paths.py`: `safe_component` / `safe_join`, which stop `../` tricks
- their tests in `receiver/tests/`
- the `esp-web-tools` / `esptool-js` flashing approach, **served from grendle** instead of the unpkg CDN (a public site shouldn't run someone else's live JavaScript). Their licence files come along.
- the house look (palette, project cards, board art)

**Left behind:** the 6,169-line forked `index.html` and the fork itself.

### Pages and endpoints

| Who | Path | Does |
|---|---|---|
| Anyone | `GET /` | Project cards: public projects, plus granted ones when logged in |
| Anyone | `GET /p/<project>` | Project page with the **Flash** button |
| Anyone / granted | `GET /files/<project>/<ver>/<file>` | Download. Private projects are checked against grants on every request. |
| Devices | `GET /ota/v1/<project>/<channel>/manifest.json` (+ `.sig`) | The signed manifest picked for this device |
| Devices | `GET /files/<project>/<ver>/firmware.bin` | The OTA image (public) |
| Users | `/login`, `/logout`, `/invite/<token>`, `/account` | Sign in, accept an invite, change password |
| Admin | `/admin/users`, `/admin/projects`, `/admin/releases`, `/admin/devices` | Invites, grants, visibility, channels, pinning, fleet view |
| CI | `POST /api/v1/publish` | Token + **signature checked** before anything is stored |
| Monitors | `GET /healthz` | Liveness for Hermod's alerting |

### Data model

```
users     (id, name, password_hash[argon2], is_admin, totp_secret, created)
invites   (token_hash, created_by, expires[7 days], used_by)
sessions  (token_hash, user_id, expires, csrf_token)
projects  (id, name, chip, visibility[public|private], description, art)
grants    (user_id, project_id)                       ← "friend can see plonkwave"
releases  (project_id, version, manifest, sig, files, published_at)
channels  (project_id, name[stable|beta], version)
devices   (device_id[random], project_id, version, channel, last_seen, pinned_version)
audit_log (when, who, what)                           ← every admin change
```

### Account security
- **Invite links only.** No public sign-up. A link is single-use and expires in 7 days. It's marked used in **one atomic database update**, so two browser tabs can't both use it.
- Passwords hashed with **argon2**. **TOTP** on the admin account; the last accepted time-step is stored, so a code can't be reused.
- **A command-line tool on grendle** (`plonkflash-admin`, run with `docker exec`) creates the first admin and resets a lost password or TOTP. Lockouts don't need a database hack.
- **Session cookie:** `__Host-session`, `HttpOnly`, `Secure`, `SameSite=Lax`, no `Domain`. The `__Host-` prefix pins it to `flash.plonklab.com` exactly. That matters because `adventure.plonklab.com` counts as the same *site* to the browser, so `SameSite` alone wouldn't stop it from sending our cookie. **Every form carries a CSRF token, and that's the real protection.**
- Every page sends a strict **Content-Security-Policy** (scripts only from our own server).
- Login is slowed after failures, and a **fail2ban jail** on the app's log bans repeat offenders. Real client IPs reach the app (see section 9), so this actually works.
- **Limits:** publish uploads capped (16 MB per file), device records capped per project, so nobody can fill the disk.
- **No outgoing email.** Aaron sends invite links himself. A forgotten password = Aaron resets it in admin.

### Channels and pinning (later phase)
Each project has a **`stable`** and a **`beta`** channel, and each points at one signed release. A device follows the channel built into its firmware. Aaron can **pin** any single device to a version from the admin fleet view. That covers "try it on one board first" for a fleet our size. Percentage rollouts would add complexity we can't even test properly with a handful of boards, so they're out.

---

## 9. grendle: the box itself

What the read-only survey found on 2026-11-28, and what the bring-up script will do:

| Area | Found | Script does |
|---|---|---|
| Hostname | `vm3298`; cloud-init resets it on every boot (`preserve_hostname: false`, `update_hostname` runs each boot) | Set **`grendle`**, add `/etc/hosts` line, cloud-init `preserve_hostname: true`. `manage_etc_hosts` appears only in unused templates under `/etc/cloud`; the script also checks the DreamHost-supplied data (root-only) for it. |
| SSH | Keys only, root by key; DreamHost's `00-hardening.conf` leaves out post-quantum key exchange; `MaxStartups 500:50:1000` | Drop-in `00-grendle.conf` (sorts before theirs, so it wins): `PermitRootLogin no`, `AllowUsers plonk`, `mlkem768x25519-sha256` first. **`MaxStartups 10:30:100` goes in `99-grendle-last.conf`**, because a Debian 13 container test showed it's *last*-wins: in `00-grendle.conf` it lost to DreamHost's value. Checked with `sshd -t` and `sshd -T`. Also, `AllowUsers` *adds up* across files. No other file sets it today (checked), and the script refuses to run if one does. |
| `debian` user | DreamHost default, has sudo | Stays, but can't log in over SSH (`AllowUsers plonk`) |
| Firewall | ufw on, IPv6 on | Make sure only 22/tcp, 80/tcp, 443/tcp+udp are allowed (add, never reset) |
| LLMNR | Listening on port 5355, public interface | Off (`systemd-resolved` drop-in) |
| Updates | unattended-upgrades on | Leave; `--status` reports "reboot needed" |
| fail2ban | Running, SSH jail | Leave; PlonkFlash jail added in phase 4 |
| Docker | Not installed | Docker CE from Docker's apt repo; `daemon.json`: log rotation (10 MB × 3) and **`"ip": "127.0.0.1"`** |
| Caddy | — | Container on the **host network**, one site block per hostname, **admin API off** (`admin off`, otherwise it listens on `127.0.0.1:2019`); placeholder page until PlonkFlash arrives |
| Image updates | unattended-upgrades covers Debian packages only, **not** Docker images | Caddy and app images pinned to exact tags; a monthly check bumps them on purpose (the `compose_pins.py` habit from Hermod) |

**How traffic reaches the app:**

```
 internet ──▶ ufw (22, 80, 443 only) ──▶ Caddy  (host network, listens on 80/443)
                                            │  http://127.0.0.1:8100
                                            ▼
                                         PlonkFlash app (host network, bound to 127.0.0.1 only)
```

Both containers use the host's network, so Docker doesn't add any firewall rules of its own, and ufw really is the whole firewall. The app only listens on `127.0.0.1`, so the only way in is through Caddy. It also sees Caddy as `127.0.0.1` and trusts the client IP Caddy reports (`X-Forwarded-For`) from there and nowhere else. That's what makes login throttling and fail2ban see real attackers.

**The Docker trap, as a safety net:** a container port published the normal way (`ports:`) is open to the internet **even if ufw blocks it**, because Docker writes its own firewall rules. We don't publish ports at all. `daemon.json` also sets `"ip": "127.0.0.1"`, so a careless `ports: "8080:80"` later lands on localhost. Phase 1 tests this for **IPv6 too** (`ss -ltnp` after a test container), because I'm not sure the setting covers it.

**Script conventions** (copied from `tools/hermod/nginx2root/…sh`, `tools/hermod/quick-wins-2026-10-03.sh`, `tools/heimdall/ssh-hardening.sh`):
- A header table of WHY / WHAT / HOW, plus `--status` (looks, changes nothing) and `--rollback`.
- Every changed file is backed up first under `/root/grendle-bringup-backups-<date>/<original path>` (the `backup()` helper).
- Each step is checked and reported ✅/❌, the script is safe to re-run, and it writes a log readable by plonk.
- SSH step: **keep your session open** until a fresh login works. Fallback: DreamHost's web console (to confirm in the panel before running).

---

## 10. Implementation plan

Each phase ends with a check that proves it works. Every phase is a branch plus a PR; **Aaron merges**. Flashing a board: **ask first, every time**.

### Phase 0: this plan
- Publish this plan as a polished web page; commit the Markdown to `PlonkFlash/docs/PLAN.md` once the repo exists.
- **Done when:** Aaron approves.

### Phase 1: grendle bring-up *(plonklab-ops, branch `feat/grendle-bringup`, already created and still empty)*
- `tools/grendle/grendle-bringup-<date>.sh`: everything in section 9.
- `tools/grendle/caddy/`: Caddyfile + compose, with placeholder pages for `flash.`, `ota.`, `adventure.`.
- Wiki page `homelab/grendle` (published with `wiki_sync --push --only`).
- **Done when:**
  - a scan from outside shows only 22/80/443 open on both IPv4 and IPv6
  - a fresh SSH login shows no post-quantum warning, and root and `debian` are refused
  - all three hostnames serve valid Let's Encrypt HTTPS
  - `grendle` survives a reboot
  - `--status` is all green

### Phase 2: signing and the manifest *(PlonkFlash repo, created via the new-project-setup skill)*
- Rename the old Forgejo repo to `PlonkFlash-legacy` first (Aaron's action, or his OK for me to do it). Hermod's live site is unaffected.
- `docs/MANIFEST.md`: the format spec (section 5).
- `tools/plonk-release`: a small readable Python CLI with `keygen`, `sign`, `verify`, and `make-manifest`.
- **Test vectors:** a fixed key, manifest and signature, checked in Python **and** later on the device, so both sides prove they agree.
- Aaron generates the real keys on Odin, stores them, and adds the repo secret.
- **Done when:** sign/verify round-trips, tampering with one byte of the manifest or signature fails, and the test vectors pass.

### Phase 3: PlonkOTA library MVP *(new repo PlonkOTA)*
- Check, verify, download, install, confirm (section 7): our own download loop, the `verifyRollbackLater()` override, the refuse-failed-version rule, the random device ID.
- Host tests (PlatformIO `native`) for manifest parsing, version comparison, the test vectors (verify-only, because ECDSA signatures differ every time they're made) and the size checks.
- **Release guard:** a check like the `SHOT BEGIN` guard in PlonkWave's `package_release.sh`, failing any release build that contains the test key.
- A bench test on the CoreS3 against a **local test server** signed with the test key:
  - the happy path
  - wrong signature
  - wrong chip or board
  - same or older version
  - hash mismatch
  - **power pulled mid-download**
  - **a build whose self-test fails → rolls back, and is not reinstalled on the next check**
  - **Manual mode: no request reaches the test server for 24 h** until "Check for updates" is pressed (proved from the server's log)
  - **Telemetry off: requests carry no device ID and no version** (proved from the server's log)
- **Done when:** every one of those cases behaves as designed on real hardware.

### Phase 4: PlonkFlash server MVP, public projects only
- FastAPI app, SQLite, publish API with signature check, OTA endpoints, flasher pages for public projects, `/healthz`, `deploy/` (compose + install script with `--rollback`, Hermod style).
- **Spike:** esp-web-tools downloads from a same-origin URL (needed for private projects in phase 6).
- Dev instance on Hermod first, then grendle.
- **Done when:**
  - CI-style publish with a test key works and an unsigned or bad-signature publish is refused
  - a CoreS3 flashes from the public page
  - the pytest suite passes

### Phase 5: PlonkWave end to end
- PlonkWave adopts PlonkOTA:
  - self-test + confirm
  - an "Update available" banner, then install on tap (the app's choice, section 7)
  - **settings for update mode and telemetry**, on the device and in the setup portal, plus a **"Check for updates"** button
  - `PLONK_FW_VERSION` from `VERSION`
- `release.yml` becomes **three jobs**: build → sign → publish to grendle (factory + OTA images). This also fixes the shared-container weakness in today's version. First, check which `upload-artifact` / `download-artifact` versions our Forgejo runner supports, so files can pass between jobs.
- **Two releases, because 1.0.x has no OTA yet:**
  1. Ship **1.1.0** (the first with PlonkOTA) and flash it **by USB from `flash.plonklab.com`**.
  2. Ship **1.1.1**, and watch that board update itself over the air.
- **Done when:** a board running 1.1.0 updates itself to 1.1.1 from a merge to `main`, with no USB involved, and its settings survive.

### Phase 6: accounts and private projects
- Invites, login, sessions, CSRF, argon2, TOTP for admin, per-user grants, the PlonkFlash fail2ban jail, audit log.
- **Done when:**
  - a test friend account sees exactly its granted project and gets **403** on every other private file, by URL as well as through the page
  - an invite link works once and then never again

### Phase 7: fleet features and operations
- Device check-in view, channels (`stable` / `beta`), per-device pinning.
- **Nightly backup:** Hermod **pulls** SQLite and the files from grendle over SSH with a restricted key, so grendle never holds credentials into the lab.
- Hermod alerting checks `https://flash.plonklab.com/healthz` and the certificate's expiry, and alerts through ntfy.
- **Done when:**
  - a `beta` release reaches only the beta board
  - a pinned board stays put
  - a restore drill from the backup works
  - taking the app down triggers an alert

### Phase 8: retire the old PlonkFlash
- Point other opted-in projects (Freebird, PlonkDucky, …) at the new pipeline.
- `flash.plonk.lab` becomes the new PlonkFlash's dev instance, or is removed. Archive `PlonkFlash-legacy` (keeping CiferTech's credit).

### Not in this plan (parked)
- PlonkAdventure production on `adventure.plonklab.com`: Caddy is ready for it, but it gets its own plan.
- Secure Boot or flash encryption (irreversible eFuses).
- Browser-side signature check before a USB flash (nice to have; doesn't close the gap in section 3).
- Per-device OTA tokens for private images.

---

## 11. Risks and how we handle them

| Risk | Handling |
|---|---|
| SSH lockout during hardening | Session stays open, `sshd -t` before reload, test a fresh login, DreamHost web console as fallback |
| Docker opens ports past ufw | Only Caddy is public; `"ip": "127.0.0.1"` in `daemon.json`; an outside port scan in every phase's check |
| Arduino quietly confirms every image before `setup()` | `verifyRollbackLater()` override, kept linked; the phase 3 rollback test proves it |
| A bad release bricks boards in the field | Inactive-slot writes, hash + image check **before** switching, probation + local self-test + rollback, refuse a failed version, `beta` channel first |
| A bad release reinstalls itself forever | `esp_ota_get_last_invalid_partition()` refuse rule |
| Signing key leaks | Separate CI job, repo-level secret, next-key slot already trusted, rotation without bench visits |
| Test key ships in a release | CI release guard (phase 3) |
| Docker images go stale (not covered by unattended-upgrades) | Pinned tags + monthly bump check |
| Server hacked | OTA unaffected (no key on the box); USB-flash gap stated openly; hardening + updates + fail2ban |
| PlonkWave's `app1` is 6.19 MB, slightly smaller than `app0` | The library checks the image size against the target slot before downloading (today's app is 2.7 MB) |
| Let's Encrypt roots change | Devices use the IDF certificate bundle, which is refreshed with every firmware update; and the signature, not TLS, is what protects the firmware |
| A single VPS goes down | OTA just retries later; nightly backups; rebuild from repo scripts |
| Promo price renews at $10.99/mo after 2 years | Noted, not a technical risk |

---

## 12. Verification, end to end

The whole system counts as working when all of these are true at once:

1. An outside port scan of grendle (IPv4 + IPv6) shows only 22, 80, 443.
2. `flash.plonklab.com` and `ota.plonklab.com` serve valid HTTPS.
3. Logged out, the site shows public projects only. A friend account sees public projects plus its granted one, and gets 403 on every other private file.
4. A CoreS3 flashes PlonkWave over USB from the public page and keeps its settings (NVS past `app0`).
5. A version bump merged to PlonkWave's `main` produces a signed release on grendle with no human steps.
6. A board running an OTA-capable version updates itself, reboots, passes its self-test, and reports the new version in the admin fleet view.
7. A tampered manifest, a wrong signature, a wrong chip or board, an older version, or a cut download is refused, and the board keeps running its current firmware.
8. A build that fails its self-test rolls back by itself, and is not installed again.
9. A board in Manual mode makes no request to grendle until its owner presses "Check for updates", and a board with telemetry off sends no device ID or version.
10. A restore drill from Hermod's backup brings the server back.

---

## 13. Repos and files touched

| Repo | New or changed |
|---|---|
| `plonklab-ops` | `tools/grendle/` (bring-up script, `caddy/`), wiki page `homelab/grendle`, README "Testing" block |
| `PlonkFlash` (new) | `app/` (FastAPI), `templates/`, `static/` (vendored esp-web-tools/esptool-js), `deploy/`, `tools/plonk-release`, `ci/`, `docs/PLAN.md` + `docs/MANIFEST.md`, `tests/` |
| `PlonkOTA` (new) | `src/` (IDF core + Arduino wrapper), `keys/` (public keys), `test/` (native), `examples/` |
| `PlonkWave` | `platformio.ini` (dependency + version flag), `src/net/` (OTA + self-test), `src/ui/` (banner), `.forgejo/workflows/release.yml` |
| `PlonkFlash-legacy` (renamed) | Nothing until phase 8 |

---

## 14. How this plan was checked

- **grendle facts** come from a read-only survey over SSH on 2026-11-28: OS, SSH config files, ufw, packages, cloud-init, listening ports.
- **Arduino and ESP-IDF facts** were read from the installed framework, not from memory:
  - `framework-arduinoespressif32/cores/esp32/esp32-hal-misc.c` (the auto-confirm before `setup()`)
  - `framework-arduinoespressif32-libs/esp32s3/sdkconfig` (rollback on; `DECRYPT_CB` off; `HAVE_TIME_DATE` off; certificate bundle on)
  - `esp_https_ota.h`
- **PlonkWave facts** are from its `platformio.ini`, `partitions.csv` and `release.yml`.
- **An independent review** of the first draft found 14 issues. They're folded in above: separate CI jobs, Arduino's auto-confirm, the reinstall loop, the two-release first OTA, DER signatures, host networking for real client IPs, `__Host-` cookies, the device ID, and dropping percentage rollouts.

## 15. Right after approval

1. Load the artifact-design skill and build this plan as a **polished web page**: real diagrams for the big picture, the trust model, the release flow and the device flow. Publish it privately and send Aaron the link.
2. Start **Phase 1**: write the grendle bring-up script on `feat/grendle-bringup`, run its checks on Odin (`bash -n`, plus a Debian 13 container test of the SSH drop-in order with `sshd -T`), stage it, and walk Aaron through it **before** he runs it.
