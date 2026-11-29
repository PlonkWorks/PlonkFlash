# The release manifest (schema 1)

Every release is described by one small JSON file, `manifest.json`, and its signature,
`manifest.sig`. A device installs an update **only** if the signature checks out against a public
key built into its firmware, and the manifest's contents match the device. The server stores and
serves these two files, but never makes or changes them: it only has the public key.

`tools/plonk-release` makes, signs and checks them (see its `--help`).

## An example

```json
{
  "schema": 1,
  "project": "plonkwave",
  "version": "1.1.0",
  "chip": "ESP32-S3",
  "board": "m5stack-cores3",
  "released": "2026-12-05T21:14:00Z",
  "ota": {
    "url": "https://ota.plonklab.com/files/plonkwave/1.1.0/PlonkWave-Launcher-1.1.0.bin",
    "size": 2718704,
    "sha256": "9f2c0e…(64 hex digits)"
  },
  "factory": {
    "url": "https://flash.plonklab.com/files/plonkwave/1.1.0/PlonkWave-factory-1.1.0.bin",
    "size": 2783232,
    "sha256": "41ab77…(64 hex digits)"
  },
  "source": {
    "repo": "PlonkWorks/PlonkWave",
    "commit": "1a09af6c3f835751e1ac6b8480e6d760c192664e",
    "run_id": 46227708982
  },
  "notes": "Station logos; faster reconnect."
}
```

## Fields

| Field | Required | Rule | What it's for |
|---|---|---|---|
| `schema` | yes | the number `1` | Lets a later format be told apart. A device refuses a schema it doesn't know. |
| `project` | yes | 1–32 of `a-z 0-9 -`, starting with a letter or digit | Must equal the project name built into the firmware |
| `version` | yes | `MAJOR.MINOR.PATCH`, plain numbers, no leading zeros, no suffix (`1.2.3`, never `1.2`, `v1.2.3`, `1.2.3-rc1` or `01.2.3`) | A device installs only a version **newer** than the one it runs |
| `chip` | yes | `ESP32` or `ESP32-` + upper-case letters/digits (`ESP32-S3`, `ESP32-C6`) | Must equal the device's chip |
| `board` | yes | 1–48 of `a-z 0-9 -` | Must equal the device's board, so two boards with the same chip can never swap firmware |
| `released` | yes | UTC, exactly `YYYY-MM-DDTHH:MM:SSZ` | **Information only.** Devices don't keep trustworthy time, so nothing security-related depends on it. |
| `ota` | yes | an image object (below) | The app on its own (`PlonkWave-Launcher-1.1.0.bin`): what devices download over the air, and what a launcher installs from SD |
| `factory` | yes | an image object (below) | The merged image (`PlonkWave-factory-1.1.0.bin`): bootloader + partition table + app, which the web flasher writes at offset 0x0 over USB |
| `source` | no | `repo` = `Owner/Name`, `commit` = 40 lower-case hex digits, `run_id` = a positive whole number | **Information only:** which build produced the images. Central signing checks all three before anyone is asked to approve, and recording them makes every release traceable. |
| `notes` | no | text, at most 1000 characters | Shown to the owner in "Update available" |

**An image object** has exactly three fields: `url`, `size` (bytes, a whole number above 0) and
`sha256` (64 lower-case hex digits). The `url` must be where the server serves the image:
`https://<host>/files/<project>/<version>/<file>`, with the manifest's own project and version.
`<file>` is letters, digits, `.`, `_` and `-`, ends in `.bin`, and differs between the two
images. The server serves each image under exactly that name.

### Image file names

Every release names its images **`<Name>-<type>-<version>.bin`** (Aaron, 2026-11-29, for every
project), so a downloaded file says what it is:

| Image | Name | What it is |
|---|---|---|
| `factory` | `PlonkWave-factory-1.0.2.bin` | The complete install, written at 0x0 |
| `ota` | `PlonkWave-Launcher-1.0.2.bin` | The app on its own: for bmorcelli's Launcher (SD install), and for OTA |

`<Name>` is the project id with its capitals, from `ci/projects.json`. The release pipeline
(`tools/release_check.py`) refuses a build whose images aren't named this way. The rule itself is
`plonkmanifest.image_file_names`.

Releases signed before this rule keep the names their manifest gives: **PlonkWave 1.0.1** is
`factory.bin` and `firmware.bin`, and stays that way, because its manifest is signed. So do the
test vectors in `tests/vectors/`.

**Unknown fields:** devices and the server **ignore** fields they don't know, so later additions
don't break older firmware. `plonk-release` refuses unknown fields when it *makes* or *checks* a
manifest, so a typo can't slip into a signed release.

## The signature

- **Algorithm:** ECDSA on curve **P-256** with **SHA-256**.
- **What's signed:** the **exact bytes** of `manifest.json`, as stored. Nothing is re-formatted
  or "canonicalized" before checking, so a single changed byte (even whitespace) breaks the
  signature. That's intended.
- **Encoding:** **DER**, exactly what `openssl dgst -sha256 -sign` writes (70–72 bytes, usually).
  `mbedtls_pk_verify` on the device and Python's `cryptography` on the server both read DER
  directly. A browser check would need raw `r‖s`; convert it there if that's ever built.
- **Keys:** a device trusts two public keys, *current* and *next*, so the signing key can be
  rotated without bricking anything (see `docs/KEYS.md`). A manifest is valid if **either** key
  verifies it.

## How it's written

`plonk-release make-manifest` writes the fields in the order above, as UTF-8 JSON indented by
2 spaces, with a final newline. The same inputs always give the same bytes. Only the signature
matters for checking, though: any valid JSON with the right fields would verify, if it was the
file that got signed.

## What a device checks, in order

1. The signature, against the current or the next public key. **Fail → stop.**
2. `schema` is 1; `project`, `chip` and `board` match the device.
3. `version` is newer than the running version, and isn't a version that already failed here.
4. `ota.size` fits the inactive OTA slot.
5. After downloading: the image's size and sha256 match `ota`. **Only then** is the boot
   partition switched.

## Test vectors

`tests/vectors/` holds a fixed public key, a manifest, its signature, and deliberately broken
copies. Python checks them in `tests/`, and PlonkOTA's device tests check the **same files**, so
both sides prove they agree byte for byte. See `tests/vectors/README.md`.
