#!/usr/bin/env bash
# make-vectors.sh: how the files in tests/vectors/ were made (run once, 2026-11-29).
#
# The keys and signatures are random, so running this again gives DIFFERENT files. That's why
# the outputs are committed and never regenerated: PlonkOTA's device tests check these exact
# bytes. Only re-run it on purpose, and update PlonkOTA's copy in the same change.
#
# The private test keys are deleted at the end. This repo may be public, so it never holds a
# private key, not even a test one. Nobody can make a new "valid" signature for these vectors,
# and they don't need to.
#
#   usage: tests/vectors/make-vectors.sh          (from the repo root)
set -euo pipefail

OUT=tests/vectors
TOOL=tools/plonk-release
WORK=$(mktemp -d)                         # the private keys live only here
trap 'rm -rf "$WORK"' EXIT

# Two tiny stand-in "images", so the sizes and hashes in the manifest are easy to check by hand.
printf 'PlonkFlash test vector: OTA image (firmware.bin)\n'      > "$OUT/firmware.bin"
printf 'PlonkFlash test vector: factory image (factory.bin)\n'   > "$OUT/factory.bin"

# The signing key, and an unrelated key that must NOT verify anything.
"$TOOL" keygen --out-dir "$WORK" --name test-signing
"$TOOL" keygen --out-dir "$WORK" --name test-other
cp "$WORK/test-signing.pub.pem" "$OUT/test-signing.pub.pem"
cp "$WORK/test-other.pub.pem"   "$OUT/test-other.pub.pem"

# A complete manifest, with every optional field, at a fixed time.
"$TOOL" make-manifest --project plonkwave --version 1.2.3 --chip ESP32-S3 --board m5stack-cores3 \
    --ota "$OUT/firmware.bin" --factory "$OUT/factory.bin" \
    --released 2026-11-29T12:00:00Z --notes "Test vector. Not a real release." \
    --source-repo PlonkWorks/PlonkWave --source-commit 1a09af6c3f835751e1ac6b8480e6d760c192664e \
    --source-run-id 46227708982 \
    --out "$OUT/manifest.json"
"$TOOL" sign --manifest "$OUT/manifest.json" --out "$OUT/manifest.sig" \
    --key-file "$WORK/test-signing.pem" --pubkey "$OUT/test-signing.pub.pem"

# Broken copies, one change each. Every one of these must be REFUSED.
python3 - "$OUT" <<'PY'
import sys, pathlib
out = pathlib.Path(sys.argv[1])
manifest = (out / "manifest.json").read_bytes()
sig = (out / "manifest.sig").read_bytes()

def flip(data, index):                     # change exactly one bit of one byte
    b = bytearray(data); b[index] ^= 0x01; return bytes(b)

# The version digit 3 -> 2 ("1.2.3" -> "1.2.2"): a meaningful change, still valid JSON.
pos = manifest.index(b'"1.2.3"') + 5
assert manifest[pos:pos+1] == b"3"
(out / "manifest-version-changed.json").write_bytes(manifest[:pos] + b"2" + manifest[pos+1:])
# One whitespace byte added: the JSON means the same, but the bytes differ, so it must fail.
(out / "manifest-extra-space.json").write_bytes(manifest.replace(b'{\n', b'{ \n', 1))
# The signature with one bit flipped, in the middle (inside r or s, not the DER header).
(out / "manifest-sig-bitflip.sig").write_bytes(flip(sig, len(sig) // 2))
PY

echo "vectors written to $OUT (private keys deleted)"
