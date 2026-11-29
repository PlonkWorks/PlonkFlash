# Release signing keys

Devices install firmware only if its manifest is signed by a key they trust (`docs/MANIFEST.md`).
There are two key pairs, so the signing key can be replaced without a trip to the bench:

| Key | Private half lives | Public half lives | Used for |
|---|---|---|---|
| **`release-current`** | Aaron's password manager **and** PlonkFlash's `release` environment secret `PLONK_RELEASE_SIGNING_KEY` | `keys/release-current.pub.pem` here, and built into every firmware | Signing every release |
| **`release-next`** | Aaron's password manager **only**. Never on GitHub. | `keys/release-next.pub.pem` here, and built into every firmware | Nothing, until a rotation |

**The private halves are never committed, never on grendle, and never pass through Kate.** Only
Aaron handles them. The public halves are safe to publish: anyone may check a signature.

## Making the keys (once, Aaron, on Odin)

The private keys are made in a **RAM-only folder** (`/dev/shm`), so they never touch a disk, and
the folder is wiped at the end. Run each step yourself. Kate doesn't read this folder.

```bash
cd ~/Projects/PlonkWorks/PlonkFlash
K=$(mktemp -d -p /dev/shm plonk-keys-XXXX)          # RAM only, mode 700
tools/plonk-release keygen --out-dir "$K" --name release-current
tools/plonk-release keygen --out-dir "$K" --name release-next
```

Each `keygen` prints a **fingerprint**. Note both.

1. **Password manager:** save `$K/release-current.pem` and `$K/release-next.pem` there (as file
   attachments or secure notes, named so you'll recognise them). This is the only backup. If both
   copies of `release-current` are lost, you rotate to `release-next`. If `release-next` is
   lost too, every board needs a USB flash.
2. **GitHub, current key only:** store it as the `release` environment's secret. It's read from
   the file, so the key is never on screen:
   ```bash
   GH_TOKEN=$(gh auth token -u plonklab) gh secret set PLONK_RELEASE_SIGNING_KEY \
       --env release -R PlonkWorks/PlonkFlash < "$K/release-current.pem"
   ```
3. **Public keys into the repo:** copy them where Kate can pick them up, then wipe the folder:
   ```bash
   cp "$K/release-current.pub.pem" "$K/release-next.pub.pem" keys/
   rm -rf "$K"
   ```
   Tell Kate. She commits the two `.pub.pem` files on a branch, records the fingerprints below,
   and opens the PR.

## Fingerprints

`tools/plonk-release fingerprint keys/<name>.pub.pem` prints these. They're the SHA-256 of the
key's DER-encoded public key, so they can be compared on any machine.

| Key | Fingerprint | Made |
|---|---|---|
| `release-current` | `SHA256:31c4fa3c87a050967b52b039cfd0886f700585ad8c8d6f1a38051709ac78feb5` | 2026-11-29, by Aaron on Odin |
| `release-next` | `SHA256:ac3aa490065a347233267b6a00242964feb6e2f599de1750fe8101c072695947` | 2026-11-29, by Aaron on Odin |

Compare these with what `keygen` printed when the keys were made. If a `.pub.pem` here ever
prints a different fingerprint, it's been swapped: stop and find out why.

## Rotating (if the current key leaks, or on purpose)

1. Put `release-next`'s private key into the `release` environment secret, in place of `release-current`.
   Every board already trusts it, so the next release installs normally.
2. Make a **new** `release-next` pair, the same way as above.
3. Ship a firmware release whose built-in keys are the old `release-next` (now current) and the
   new `release-next`. From then on, the leaked key isn't trusted by updated boards.
4. Update the table above, and the `.pub.pem` files here.

## The test keys are different

`tests/vectors/test-signing.pub.pem` is a **test** key, and its private half was deleted when the
vectors were made. Real firmware must never trust it: PlonkOTA's release check fails any release
build that contains it.
