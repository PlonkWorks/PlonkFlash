#!/usr/bin/env python3
"""
esp_app_sign.py: sign an ESP-IDF app the way a board checks it, and put a factory image together.

For projects whose app must carry an ESP-IDF signature (ci/projects.json "app_signing"), such as
PlonkAdventure: without secure boot, a running app only accepts an update signed by the key that
signed ITSELF (IDF 6.0.2, secure_boot_signatures_app.c). So the image the flasher installs must be
signed with the game's key, or that board would refuse every later update (docs/PLAN.md, Update 4).

    esp_app_sign.py sign   --app UNSIGNED.bin --key-env VAR --pubkey KEY.pub.pem --chip ESP32-C5 --out SIGNED.bin
    esp_app_sign.py verify --app SIGNED.bin --pubkey KEY.pub.pem
    esp_app_sign.py merge  --layout layout.json --parts DIR --app SIGNED.bin --keep-clear-from 0x630000 --out FACTORY.bin

The signature is ESP-IDF's "Secure Boot V2" format, ECDSA P-256 (what CONFIG_SECURE_SIGNED_APPS_
ECDSA_V2_SCHEME checks), built exactly as Espressif's espsecure builds it (esptool 5.3.1):

    1. pad the image with 0xFF to a multiple of 4096 bytes
    2. digest = SHA-256(padded image); sign it with ECDSA P-256 (openssl dgst -sha256 -sign)
    3. a 1216-byte block:  magic 0xE7, version 0x03 (ECDSA), 0x00 (SHA-256), 1 pad byte,
                           digest (32), curve 2 = P-256 (1), public key x‖y (64), signature r‖s (64),
                           1031 zero bytes, CRC32 of all that (4), 16 zero bytes
       Every number in it (x, y, r, s, the CRC) is LITTLE-endian.
    4. pad the block with 0xFF to 4096 bytes and append it to the padded image

Only the Python standard library and the openssl command, like tools/plonk-release: `sign` runs in
the sign job, which holds the keys and must run no third-party code. The tests check every
signature this makes with espsecure itself (a test-only dependency), the other implementation.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib

SECTOR = 4096
SIG_BLOCK_SIZE = 1216
SIG_MAGIC, SIG_VERSION_ECDSA, SHA_256, CURVE_P256 = 0xE7, 0x03, 0x00, 2
BLOCK_LAYOUT = "<BBBx32sB64s64s1031x"          # everything before the CRC, as espsecure packs it

IMAGE_MAGIC = 0xE9                             # the first byte of every ESP app/bootloader image
CHIP_ID_OFFSET = 12                            # esp_image_header_t.chip_id (uint16, little-endian)
CHIP_IDS = {                                   # esp_app_format.h, ESP-IDF 6.0.2
    "ESP32": 0x0000, "ESP32-S2": 0x0002, "ESP32-C3": 0x0005, "ESP32-S3": 0x0009,
    "ESP32-C2": 0x000C, "ESP32-C6": 0x000D, "ESP32-H2": 0x0010, "ESP32-P4": 0x0012,
    "ESP32-C5": 0x0017,
}

# The parts a factory image may hold besides the app. Anything else in a layout is refused.
PART_FILES = ("bootloader.bin", "partition-table.bin", "ota_data_initial.bin")
APP = "APP"                                     # the layout's placeholder for the (signed) app


class Refused(Exception):
    """Invalid input, or a signature that doesn't check out. The message says what, plainly."""


# --- openssl and keys --------------------------------------------------------------------------
def openssl(*args, input_bytes=None) -> bytes:
    result = subprocess.run(["openssl", *args], input=input_bytes, capture_output=True)
    if result.returncode != 0:
        raise Refused(f"openssl {args[0]} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def public_point(pubkey_pem: str) -> tuple[int, int]:
    """(x, y) of a P-256 public key. Refuses any other kind of key."""
    text = openssl("pkey", "-pubin", "-in", pubkey_pem, "-noout", "-text").decode()
    if "prime256v1" not in text and "P-256" not in text:
        raise Refused(f"{pubkey_pem} isn't a P-256 public key")
    der = openssl("pkey", "-pubin", "-in", pubkey_pem, "-outform", "DER")
    point = der[-65:]                           # SubjectPublicKeyInfo ends with 04 ‖ x ‖ y
    if point[0] != 0x04:
        raise Refused(f"{pubkey_pem}: not an uncompressed P-256 point")
    return int.from_bytes(point[1:33], "big"), int.from_bytes(point[33:], "big")


def le32(n: int) -> bytes:
    """A 256-bit number as 32 little-endian bytes (micro-ecc's "native" order, as espsecure writes)."""
    return n.to_bytes(32, "big")[::-1]


def from_le32(b: bytes) -> int:
    return int.from_bytes(b[::-1], "big")


def der_to_rs(der: bytes) -> tuple[int, int]:
    """openssl's signature, SEQUENCE { INTEGER r, INTEGER s }, as two numbers."""
    def integer(at):
        if der[at] != 0x02:
            raise Refused("unexpected ECDSA signature encoding from openssl")
        length = der[at + 1]
        return int.from_bytes(der[at + 2:at + 2 + length], "big"), at + 2 + length
    if der[0] != 0x30:
        raise Refused("unexpected ECDSA signature encoding from openssl")
    start = 2 if der[1] < 0x80 else 3           # a P-256 signature is short: one length byte
    r, after_r = integer(start)
    s, _ = integer(after_r)
    return r, s


def rs_to_der(r: int, s: int) -> bytes:
    """Two numbers back into the DER form openssl verifies."""
    def integer(n):
        body = n.to_bytes((n.bit_length() + 7) // 8 or 1, "big")
        if body[0] & 0x80:
            body = b"\x00" + body                # keep it positive
        return b"\x02" + bytes([len(body)]) + body
    seq = integer(r) + integer(s)
    return b"\x30" + bytes([len(seq)]) + seq


def key_file_from_env(var: str, private_dir: str) -> str:
    """The private key from a CI secret, written where only we can read it (like plonk-release)."""
    pem = os.environ.get(var, "")
    if "PRIVATE KEY-----" not in pem:
        raise Refused(f"environment variable {var} doesn't hold a PEM private key")
    path = os.path.join(private_dir, "app-key.pem")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(pem if pem.endswith("\n") else pem + "\n")
    return path


# --- images ------------------------------------------------------------------------------------
def check_image_header(data: bytes, chip: str, what: str) -> None:
    """An ESP image (magic 0xE9) built for this chip. Catches a wrong file or a wrong-chip build."""
    if chip not in CHIP_IDS:
        raise Refused(f"unknown chip {chip!r} (known: {', '.join(CHIP_IDS)})")
    if len(data) < 24 or data[0] != IMAGE_MAGIC:
        raise Refused(f"{what} isn't an ESP image (no 0xE9 magic byte)")
    chip_id = struct.unpack_from("<H", data, CHIP_ID_OFFSET)[0]
    if chip_id != CHIP_IDS[chip]:
        raise Refused(f"{what} is built for chip id 0x{chip_id:04x}, not {chip} (0x{CHIP_IDS[chip]:04x})")


def has_signature_sector(data: bytes) -> bool:
    """True if the image ends in a VALID signature block: magic, version AND CRC32, as espsecure's
    validate_signature_block checks. (Only the magic byte isn't enough: an unsigned app's last
    sector starts with 0xE7 one time in 256, and that once refused a good build in CI.)"""
    if len(data) < 2 * SECTOR or len(data) % SECTOR:
        return False
    block = data[-SECTOR:-SECTOR + SIG_BLOCK_SIZE]
    return (block[0] == SIG_MAGIC and block[1] in (0x02, SIG_VERSION_ECDSA)
            and struct.unpack("<I", block[1196:1200])[0] == zlib.crc32(block[:1196]) & 0xFFFFFFFF)


def signature_block(digest: bytes, x: int, y: int, r: int, s: int) -> bytes:
    block = struct.pack(BLOCK_LAYOUT, SIG_MAGIC, SIG_VERSION_ECDSA, SHA_256, digest, CURVE_P256,
                        le32(x) + le32(y), le32(r) + le32(s))
    block += struct.pack("<I", zlib.crc32(block) & 0xFFFFFFFF)
    block += b"\x00" * 16
    assert len(block) == SIG_BLOCK_SIZE
    return block


def sign_app(unsigned: bytes, key_file: str, pubkey_pem: str, chip: str) -> bytes:
    check_image_header(unsigned, chip, "the app")
    if has_signature_sector(unsigned):
        raise Refused("the app already ends in a signature sector: CI must build it UNSIGNED")
    # The private key must belong to the COMMITTED public key: a swapped secret stops here.
    derived = openssl("pkey", "-in", key_file, "-pubout", "-outform", "DER")
    committed = openssl("pkey", "-pubin", "-in", pubkey_pem, "-outform", "DER")
    if derived != committed:
        raise Refused(f"the signing key doesn't match {pubkey_pem}: wrong secret?")
    padded = unsigned + b"\xff" * (-len(unsigned) % SECTOR)
    digest = hashlib.sha256(padded).digest()
    with tempfile.TemporaryDirectory(prefix="esp-sign-") as d:
        data_path = os.path.join(d, "image.bin")
        with open(data_path, "wb") as f:
            f.write(padded)
        der = openssl("dgst", "-sha256", "-sign", key_file, data_path)    # signs SHA-256(padded)
    r, s = der_to_rs(der)
    x, y = public_point(pubkey_pem)
    block = signature_block(digest, x, y, r, s)
    signed = padded + block + b"\xff" * (SECTOR - SIG_BLOCK_SIZE)
    verify_app(signed, pubkey_pem)               # never hand out a signature we can't check
    return signed


def verify_app(signed: bytes, pubkey_pem: str) -> dict:
    """Check a signed app the way the board will: block format, CRC, digest, key, signature."""
    if not has_signature_sector(signed):
        raise Refused("no signature sector at the end of the app")
    contents, block = signed[:-SECTOR], signed[-SECTOR:-SECTOR + SIG_BLOCK_SIZE]
    magic, version, sha, digest, curve, point, rs = struct.unpack(BLOCK_LAYOUT, block[:1196])
    if (magic, version, sha, curve) != (SIG_MAGIC, SIG_VERSION_ECDSA, SHA_256, CURVE_P256):
        raise Refused(f"not an ECDSA P-256 V2 signature block (magic {magic:#x}, version {version}, "
                      f"sha {sha}, curve {curve})")
    if struct.unpack("<I", block[1196:1200])[0] != zlib.crc32(block[:1196]) & 0xFFFFFFFF:
        raise Refused("the signature block's CRC is wrong")
    if digest != hashlib.sha256(contents).digest():
        raise Refused("the signature block's digest doesn't match the app")
    x, y = public_point(pubkey_pem)
    if point != le32(x) + le32(y):
        raise Refused(f"the app is signed by another key than {pubkey_pem}")
    r, s = from_le32(rs[:32]), from_le32(rs[32:])
    with tempfile.TemporaryDirectory(prefix="esp-verify-") as d:
        data_path, sig_path = os.path.join(d, "image.bin"), os.path.join(d, "sig.der")
        with open(data_path, "wb") as f:
            f.write(contents)
        with open(sig_path, "wb") as f:
            f.write(rs_to_der(r, s))
        ok = subprocess.run(["openssl", "dgst", "-sha256", "-verify", pubkey_pem, "-signature",
                             sig_path, data_path], capture_output=True).returncode == 0
    if not ok:
        raise Refused("the ECDSA signature doesn't verify")
    return {"signed_bytes": len(contents), "digest": digest.hex()}


# --- the factory image -------------------------------------------------------------------------
def read_layout(layout_path: str) -> list[tuple[int, str]]:
    """layout.json from the build: [{"offset": "0x2000", "file": "bootloader.bin"}, ...,
    {"offset": "0x20000", "file": "APP"}]. Only known parts, each once, the app exactly once."""
    with open(layout_path) as f:
        parts = json.load(f).get("parts")
    if not isinstance(parts, list) or not parts:
        raise Refused("layout.json has no parts")
    out, seen = [], set()
    for part in parts:
        name, offset = part.get("file"), part.get("offset", "")
        if name not in (*PART_FILES, APP) or name in seen:
            raise Refused(f"layout.json: {name!r} isn't an allowed part, or it's there twice")
        if not isinstance(offset, str) or not re.fullmatch(r"0x[0-9a-fA-F]{1,8}", offset):
            raise Refused(f"layout.json: offset {offset!r} for {name} isn't a hex number")
        if int(offset, 16) % SECTOR:
            raise Refused(f"layout.json: {name} at {offset} isn't on a 4 KB boundary")
        seen.add(name)
        out.append((int(offset, 16), name))
    if APP not in seen:
        raise Refused("layout.json has no APP")
    return sorted(out)


def merge(layout: list[tuple[int, str]], parts_dir: str, app: bytes, keep_clear_from: int, chip: str) -> bytes:
    """One image, written at 0x0, gaps 0xFF (like esptool merge-bin with every header kept).
    It must END before keep_clear_from, where the board keeps what a flash must never erase
    (PlonkAdventure: nvs + creds at 0x630000)."""
    image = bytearray()
    for offset, name in layout:
        if name == APP:
            data = app
        else:
            path = os.path.join(parts_dir, name)
            if not os.path.isfile(path) or os.path.islink(path):
                raise Refused(f"the build has no regular file {name}")
            with open(path, "rb") as f:
                data = f.read()
            if name == "bootloader.bin":
                check_image_header(data, chip, "the bootloader")
        if offset < len(image):
            raise Refused(f"{name} at {offset:#x} overlaps the part before it")
        image += b"\xff" * (offset - len(image)) + data
    if len(image) > keep_clear_from:
        raise Refused(f"the factory image ends at {len(image):#x}, past {keep_clear_from:#x}: "
                      "flashing it would erase what the board keeps there")
    return bytes(image)


# --- command line ------------------------------------------------------------------------------
def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="esp_app_sign.py")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sign")
    s.add_argument("--app", required=True)
    key = s.add_mutually_exclusive_group(required=True)
    key.add_argument("--key-env")
    key.add_argument("--key-file")
    s.add_argument("--pubkey", required=True)
    s.add_argument("--chip", required=True)
    s.add_argument("--out", required=True)
    v = sub.add_parser("verify")
    v.add_argument("--app", required=True)
    v.add_argument("--pubkey", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--layout", required=True)
    m.add_argument("--parts", required=True)
    m.add_argument("--app", required=True)
    m.add_argument("--chip", required=True)
    m.add_argument("--keep-clear-from", required=True, type=lambda t: int(t, 16))
    m.add_argument("--out", required=True)
    a = p.parse_args(argv)
    try:
        if a.command == "sign":
            with open(a.app, "rb") as f:
                unsigned = f.read()
            with tempfile.TemporaryDirectory(prefix="esp-key-") as private_dir:     # mode 700
                key_file = key_file_from_env(a.key_env, private_dir) if a.key_env else a.key_file
                signed = sign_app(unsigned, key_file, a.pubkey, a.chip)
            with open(a.out, "wb") as f:
                f.write(signed)
            print(f"signed {a.app} -> {a.out} ({len(signed):,} bytes); verified with {a.pubkey}")
        elif a.command == "verify":
            with open(a.app, "rb") as f:
                info = verify_app(f.read(), a.pubkey)
            print(f"{a.app}: valid ESP-IDF V2 ECDSA P-256 signature, {info['signed_bytes']:,} bytes signed")
        else:
            with open(a.app, "rb") as f:
                app = f.read()
            image = merge(read_layout(a.layout), a.parts, app, a.keep_clear_from, a.chip)
            with open(a.out, "wb") as f:
                f.write(image)
            print(f"wrote {a.out} ({len(image):,} bytes, ends at {len(image):#x})")
        return 0
    except Refused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
