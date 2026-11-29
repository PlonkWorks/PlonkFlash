# Test vectors

Fixed files that prove every implementation agrees on what a valid signed manifest is: the
Python tool and server here, and PlonkOTA on the device. **Never regenerate them casually**: the
keys and signatures are random, and PlonkOTA checks these exact bytes.

| File | What it is |
|---|---|
| `manifest.json` | A complete manifest, every optional field filled in, for two tiny stand-in images |
| `manifest.sig` | Its signature (DER, 71 bytes) by the test signing key |
| `test-signing.pub.pem` | The test signing key's **public** half (`SHA256:5c94de5b…6dea34`) |
| `test-other.pub.pem` | An unrelated public key: must never verify anything here |
| `firmware.bin`, `factory.bin` | The stand-in images the manifest describes (49 and 52 bytes) |
| `manifest-version-changed.json` | `1.2.3` changed to `1.2.2` after signing |
| `manifest-extra-space.json` | One space added. Same JSON meaning, different bytes. |
| `manifest-sig-bitflip.sig` | The signature with one bit flipped |
| `cases.json` | Every case and its only correct outcome, machine-readable for device tests |
| `make-vectors.sh` | Exactly how all of the above was made, on 2026-11-29 |

**There are no private keys here, on purpose.** `make-vectors.sh` deleted them once the
signature was made. This repo may be public, and the vectors only ever need checking, never
re-signing. Tests that need to *sign* make a throwaway key pair in a temp folder.

**These keys are for tests only.** Real devices must never trust `test-signing.pub.pem`.
PlonkOTA's release check fails any release build that contains it.
