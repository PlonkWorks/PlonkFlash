"""
tools/esp_app_sign.py: the ESP-IDF V2 app signature and the factory image, checked against
Espressif's own tools (espsecure and esptool, test-only dependencies pinned to the version ESP-IDF
6.0.2 ships). The real thing was also proven on 2026-11-30: the real PlonkAdventure build, signed
with the real game key, passes espsecure, and differs from espsecure's own signing of the same
input ONLY in the random r‖s and its CRC (docs/PLAN.md, Update 4).
"""
import importlib.util
import json
import os
import struct
import subprocess
import sys

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from conftest import ROOT

spec = importlib.util.spec_from_file_location("esp_app_sign", ROOT / "tools" / "esp_app_sign.py")
eas = importlib.util.module_from_spec(spec)
spec.loader.exec_module(eas)

C5 = "ESP32-C5"


# --- helpers ---------------------------------------------------------------------------------
def write_key(tmp_path, name="game"):
    key = ec.generate_private_key(ec.SECP256R1())
    private = tmp_path / f"{name}.pem"
    public = tmp_path / f"{name}.pub.pem"
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    public.write_bytes(key.public_key().public_bytes(serialization.Encoding.PEM,
                                                     serialization.PublicFormat.SubjectPublicKeyInfo))
    return str(private), str(public)


def esp_image(chip_id=0x17, size=3 * 4096 + 123):
    """Enough of an ESP image for these checks: magic 0xE9, the chip id at byte 12, then bytes."""
    header = bytearray(24)
    header[0] = 0xE9
    struct.pack_into("<H", header, 12, chip_id)
    return bytes(header) + os.urandom(size - 24)


def espsecure(*args):
    return subprocess.run([sys.executable, "-m", "espsecure", *args], capture_output=True, text=True)


@pytest.fixture
def keys(tmp_path):
    return write_key(tmp_path)


# --- the signature ------------------------------------------------------------------------------
def test_espressifs_own_espsecure_accepts_our_signature(tmp_path, keys):
    private, public = keys
    signed = eas.sign_app(esp_image(), private, public, C5)
    (tmp_path / "signed.bin").write_bytes(signed)
    r = espsecure("verify-signature", "--version", "2", "--keyfile", public, str(tmp_path / "signed.bin"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Signature block 0 verification successful" in r.stdout + r.stderr


def test_it_matches_espsecure_byte_for_byte_except_the_random_signature(tmp_path, keys):
    """ECDSA signatures are random, so only r‖s (64 bytes) and the CRC over them (4) may differ."""
    private, public = keys
    unsigned = esp_image()
    (tmp_path / "unsigned.bin").write_bytes(unsigned)
    r = espsecure("sign-data", "--version", "2", "--keyfile", private, "--output",
                  str(tmp_path / "theirs.bin"), str(tmp_path / "unsigned.bin"))
    assert r.returncode == 0, r.stdout + r.stderr
    ours, theirs = eas.sign_app(unsigned, private, public, C5), (tmp_path / "theirs.bin").read_bytes()
    assert len(ours) == len(theirs) and len(ours) % 4096 == 0
    sector = len(ours) - 4096
    random_parts = set(range(sector + 101, sector + 165)) | set(range(sector + 1196, sector + 1200))
    assert [i for i in range(len(ours)) if ours[i] != theirs[i] and i not in random_parts] == []


def test_our_verify_accepts_espsecures_signature_too(tmp_path, keys):
    private, public = keys
    (tmp_path / "unsigned.bin").write_bytes(esp_image())
    espsecure("sign-data", "--version", "2", "--keyfile", private, "--output", str(tmp_path / "theirs.bin"),
              str(tmp_path / "unsigned.bin"))
    assert eas.verify_app((tmp_path / "theirs.bin").read_bytes(), public)["signed_bytes"] % 4096 == 0


@pytest.mark.parametrize("where", ["app", "digest", "signature", "crc"])
def test_any_changed_byte_is_caught(keys, where):
    private, public = keys
    signed = bytearray(eas.sign_app(esp_image(), private, public, C5))
    sector = len(signed) - 4096
    offset = {"app": 100, "digest": sector + 10, "signature": sector + 120, "crc": sector + 1197}[where]
    signed[offset] ^= 0x01
    with pytest.raises(eas.Refused):
        eas.verify_app(bytes(signed), public)


def test_a_secret_that_doesnt_match_the_committed_key_is_refused(tmp_path, keys):
    _, public = keys
    other_private, _ = write_key(tmp_path, "other")
    with pytest.raises(eas.Refused, match="doesn't match"):
        eas.sign_app(esp_image(), other_private, public, C5)


def test_an_app_signed_by_another_key_doesnt_verify(tmp_path, keys):
    _, public = keys
    other_private, other_public = write_key(tmp_path, "other")
    signed = eas.sign_app(esp_image(), other_private, other_public, C5)
    with pytest.raises(eas.Refused, match="another key"):
        eas.verify_app(signed, public)


@pytest.mark.parametrize("image, why", [
    (esp_image(chip_id=0x09), "chip id 0x0009, not ESP32-C5"),
    (b"\x00" * 8192, "isn't an ESP image"),
])
def test_a_wrong_chip_or_not_an_image_is_refused(keys, image, why):
    private, public = keys
    with pytest.raises(eas.Refused, match=why):
        eas.sign_app(image, private, public, C5)


def test_an_already_signed_app_is_refused(keys):
    """CI must build the app UNSIGNED (PLAN Update 4): a signed one means the build is wrong."""
    private, public = keys
    signed = eas.sign_app(esp_image(), private, public, C5)
    with pytest.raises(eas.Refused, match="UNSIGNED"):
        eas.sign_app(signed, private, public, C5)


def test_the_key_comes_from_an_environment_variable_like_in_ci(tmp_path, keys, monkeypatch):
    private, public = keys
    (tmp_path / "app.bin").write_bytes(esp_image())
    monkeypatch.setenv("GAME_KEY", open(private).read())
    assert eas.main(["sign", "--app", str(tmp_path / "app.bin"), "--key-env", "GAME_KEY", "--pubkey", public,
                     "--chip", C5, "--out", str(tmp_path / "signed.bin")]) == 0
    assert eas.main(["verify", "--app", str(tmp_path / "signed.bin"), "--pubkey", public]) == 0
    monkeypatch.setenv("GAME_KEY", "")
    assert eas.main(["sign", "--app", str(tmp_path / "app.bin"), "--key-env", "GAME_KEY", "--pubkey", public,
                     "--chip", C5, "--out", str(tmp_path / "again.bin")]) == 1
    assert not (tmp_path / "again.bin").exists()


# --- the factory image -----------------------------------------------------------------------------
C5_LAYOUT = [{"offset": "0x2000", "file": "bootloader.bin"}, {"offset": "0x8000", "file": "partition-table.bin"},
             {"offset": "0x9000", "file": "ota_data_initial.bin"}, {"offset": "0x20000", "file": "APP"}]


@pytest.fixture
def build(tmp_path, keys):
    """A C5 build's parts as CI hands them over, plus the signed app."""
    private, public = keys
    parts = tmp_path / "parts"
    parts.mkdir()
    (parts / "bootloader.bin").write_bytes(esp_image(size=22544))
    (parts / "partition-table.bin").write_bytes(os.urandom(3072))
    (parts / "ota_data_initial.bin").write_bytes(b"\xff" * 8192)
    (tmp_path / "layout.json").write_text(json.dumps({"parts": C5_LAYOUT}))
    app = eas.sign_app(esp_image(size=40 * 4096), private, public, C5)
    (tmp_path / "app.bin").write_bytes(app)
    return tmp_path


def test_the_factory_image_is_what_esptool_merge_bin_makes(build):
    ours = eas.merge(eas.read_layout(str(build / "layout.json")), str(build / "parts"),
                     (build / "app.bin").read_bytes(), 0x630000, C5)
    p = build / "parts"
    r = subprocess.run([sys.executable, "-m", "esptool", "--chip", "esp32c5", "merge-bin", "-o",
                        str(build / "theirs.bin"), "--flash-mode", "keep", "--flash-freq", "keep",
                        "--flash-size", "keep", "0x2000", str(p / "bootloader.bin"), "0x8000",
                        str(p / "partition-table.bin"), "0x9000", str(p / "ota_data_initial.bin"),
                        "0x20000", str(build / "app.bin")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ours == (build / "theirs.bin").read_bytes()
    assert ours[:0x2000] == b"\xff" * 0x2000                      # flashed at 0x0, nothing before the bootloader


@pytest.mark.parametrize("layout, why", [
    ([{"offset": "0x2000", "file": "bootloader.bin"}], "no APP"),
    (C5_LAYOUT + [{"offset": "0x400000", "file": "evil.bin"}], "isn't an allowed part"),
    (C5_LAYOUT + [{"offset": "0x500000", "file": "bootloader.bin"}], "twice"),
    ([{"offset": "0x2100", "file": "bootloader.bin"}, {"offset": "0x20000", "file": "APP"}], "4 KB boundary"),
    ([{"offset": "8192", "file": "bootloader.bin"}, {"offset": "0x20000", "file": "APP"}], "isn't a hex number"),
])
def test_a_layout_with_anything_odd_is_refused(build, layout, why):
    (build / "layout.json").write_text(json.dumps({"parts": layout}))
    with pytest.raises(eas.Refused, match=why):
        eas.read_layout(str(build / "layout.json"))


def test_overlapping_parts_are_refused(build):
    layout = [(0x2000, "bootloader.bin"), (0x3000, "APP")]              # the 22 KB bootloader runs past 0x3000
    with pytest.raises(eas.Refused, match="overlaps"):
        eas.merge(layout, str(build / "parts"), (build / "app.bin").read_bytes(), 0x630000, C5)


def test_an_image_reaching_the_kept_area_is_refused(build):
    """PlonkAdventure keeps nvs + creds at 0x630000: a flash must never reach them."""
    with pytest.raises(eas.Refused, match="past 0x30000"):
        eas.merge(eas.read_layout(str(build / "layout.json")), str(build / "parts"),
                  (build / "app.bin").read_bytes(), 0x30000, C5)


def test_a_symlinked_part_or_a_wrong_chip_bootloader_is_refused(build):
    layout = eas.read_layout(str(build / "layout.json"))
    app = (build / "app.bin").read_bytes()
    (build / "parts" / "bootloader.bin").write_bytes(esp_image(chip_id=0x09, size=22544))
    with pytest.raises(eas.Refused, match="the bootloader is built for chip id 0x0009"):
        eas.merge(layout, str(build / "parts"), app, 0x630000, C5)
    (build / "parts" / "bootloader.bin").unlink()
    (build / "parts" / "bootloader.bin").symlink_to("/etc/hostname")
    with pytest.raises(eas.Refused, match="no regular file bootloader.bin"):
        eas.merge(layout, str(build / "parts"), app, 0x630000, C5)


def test_an_unsigned_app_whose_last_sector_starts_with_0xE7_is_still_unsigned(keys):
    """Regression (PR #24 CI): the check used to look only at that first byte, so one random build
    in 256 was refused as "already signed". Now magic, version and CRC must all agree."""
    private, public = keys
    image = bytearray(esp_image(size=40 * 4096))
    image[-4096] = 0xE7                           # the magic byte, by chance
    image[-4095] = 0x03                           # even the right version byte
    assert not eas.has_signature_sector(bytes(image))
    signed = eas.sign_app(bytes(image), private, public, C5)
    assert eas.has_signature_sector(signed) and eas.verify_app(signed, public)
