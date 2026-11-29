"""
tools/plonk-release end to end: make a key, make a manifest, sign, verify, then break things and
check that every break is refused. Keys are throwaway ones in pytest's temp folders.
"""
import json
import os
import stat

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_public_key


# --- fixtures: a throwaway key pair, two fake images, and a valid signed release -------------
@pytest.fixture
def keys(tmp_path, run):
    assert run("keygen", "--out-dir", tmp_path / "keys", "--name", "release-current") == 0
    assert run("keygen", "--out-dir", tmp_path / "keys", "--name", "release-next") == 0
    return tmp_path / "keys"


@pytest.fixture
def images(tmp_path):
    ota, factory = tmp_path / "PlonkWave-Launcher-1.4.0.bin", tmp_path / "PlonkWave-factory-1.4.0.bin"
    ota.write_bytes(os.urandom(4096))
    factory.write_bytes(os.urandom(8192))
    return ota, factory


def make_manifest(run, images, out, **overrides):
    fields = {"--project": "plonkwave", "--version": "1.4.0", "--chip": "ESP32-S3",
              "--board": "m5stack-cores3", "--released": "2026-11-29T08:00:00Z"}
    fields.update({f"--{k.replace('_', '-')}": v for k, v in overrides.items()})
    argv = ["make-manifest", "--ota", images[0], "--factory", images[1], "--out", out]
    for flag, value in fields.items():
        argv.append(f"{flag}={value}")   # "=" form, so a value like "-plonk" isn't read as a flag
    return run(*argv)


@pytest.fixture
def release(tmp_path, run, keys, images):
    """A valid, signed manifest. Returns (manifest_path, sig_path)."""
    manifest, sig = tmp_path / "manifest.json", tmp_path / "manifest.sig"
    assert make_manifest(run, images, manifest, notes="Faster reconnect.") == 0
    assert run("sign", "--manifest", manifest, "--out", sig,
               "--key-file", keys / "release-current.pem", "--pubkey", keys / "release-current.pub.pem") == 0
    return manifest, sig


def verify(run, manifest, sig, *pubkeys, **files):
    argv = ["verify", "--manifest", manifest, "--sig", sig]
    for key in pubkeys:
        argv += ["--pubkey", key]
    for name, path in files.items():
        argv += [f"--{name}", path]
    return run(*argv)


# --- the round trip ---------------------------------------------------------------------------
def test_sign_then_verify_round_trips(run, keys, images, release):
    manifest, sig = release
    assert verify(run, manifest, sig, keys / "release-current.pub.pem",
                  ota=images[0], factory=images[1]) == 0


def test_cryptography_agrees_with_the_tool(keys, release):
    manifest, sig = release
    key = load_pem_public_key((keys / "release-current.pub.pem").read_bytes())
    key.verify(sig.read_bytes(), manifest.read_bytes(), ec.ECDSA(hashes.SHA256()))   # raises if not


def test_either_of_two_trusted_keys_is_enough(run, keys, release):
    manifest, sig = release
    assert verify(run, manifest, sig, keys / "release-next.pub.pem", keys / "release-current.pub.pem") == 0


def test_the_wrong_key_is_refused(run, keys, release):
    manifest, sig = release
    assert verify(run, manifest, sig, keys / "release-next.pub.pem") == 1


# --- tampering: every single-byte change must break it -------------------------------------
def test_changing_any_one_byte_of_the_manifest_is_refused(run, keys, release, tmp_path):
    manifest, sig = release
    data = manifest.read_bytes()
    # The first byte, the last, and every 37th in between: a spread across the whole file.
    for index in sorted({0, len(data) - 1, *range(0, len(data), 37)}):
        broken = bytearray(data); broken[index] ^= 0x01
        path = tmp_path / "tampered.json"
        path.write_bytes(bytes(broken))
        assert verify(run, path, sig, keys / "release-current.pub.pem") == 1, f"byte {index} changed, still valid"


def test_changing_any_one_byte_of_the_signature_is_refused(run, keys, release, tmp_path):
    manifest, sig = release
    data = sig.read_bytes()
    for index in range(len(data)):
        broken = bytearray(data); broken[index] ^= 0x01
        path = tmp_path / "tampered.sig"
        path.write_bytes(bytes(broken))
        assert verify(run, manifest, path, keys / "release-current.pub.pem") == 1, f"sig byte {index} changed, still valid"


def test_an_image_that_does_not_match_is_refused(run, keys, release, tmp_path):
    manifest, sig = release
    other = tmp_path / "other.bin"
    other.write_bytes(b"not the firmware")
    assert verify(run, manifest, sig, keys / "release-current.pub.pem", ota=other) == 1


# --- signing safety -----------------------------------------------------------------------------
def test_sign_refuses_when_the_key_does_not_match_the_committed_public_key(run, keys, images, tmp_path):
    manifest, sig = tmp_path / "m.json", tmp_path / "m.sig"
    assert make_manifest(run, images, manifest) == 0
    assert run("sign", "--manifest", manifest, "--out", sig, "--key-file", keys / "release-next.pem",
               "--pubkey", keys / "release-current.pub.pem") == 1
    assert not sig.exists(), "a signature that doesn't verify must not be left behind"


def test_sign_takes_the_key_from_an_environment_variable(run, keys, images, tmp_path, monkeypatch):
    manifest, sig = tmp_path / "m.json", tmp_path / "m.sig"
    assert make_manifest(run, images, manifest) == 0
    monkeypatch.setenv("TEST_SIGNING_KEY", (keys / "release-current.pem").read_text())
    before = set(os.listdir(os.environ.get("TMPDIR", "/tmp")))
    assert run("sign", "--manifest", manifest, "--out", sig, "--key-env", "TEST_SIGNING_KEY",
               "--pubkey", keys / "release-current.pub.pem") == 0
    after = set(os.listdir(os.environ.get("TMPDIR", "/tmp")))
    assert not [n for n in after - before if n.startswith("plonk-sign-")], "the key's temp folder must be gone"
    assert verify(run, manifest, sig, keys / "release-current.pub.pem") == 0


def test_sign_refuses_an_empty_key_variable(run, keys, images, tmp_path, monkeypatch):
    manifest = tmp_path / "m.json"
    assert make_manifest(run, images, manifest) == 0
    monkeypatch.setenv("TEST_SIGNING_KEY", "")
    assert run("sign", "--manifest", manifest, "--out", tmp_path / "m.sig", "--key-env", "TEST_SIGNING_KEY",
               "--pubkey", keys / "release-current.pub.pem") == 1


def test_sign_refuses_an_invalid_manifest(run, keys, tmp_path):
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"schema": 1, "project": "plonkwave"}))
    assert run("sign", "--manifest", manifest, "--out", tmp_path / "m.sig",
               "--key-file", keys / "release-current.pem", "--pubkey", keys / "release-current.pub.pem") == 1


def test_keygen_makes_a_private_key_only_the_owner_can_read(keys):
    mode = stat.S_IMODE(os.stat(keys / "release-current.pem").st_mode)
    assert mode == 0o600, oct(mode)


def test_keygen_never_overwrites_a_key(run, keys):
    before = (keys / "release-current.pem").read_bytes()
    assert run("keygen", "--out-dir", keys, "--name", "release-current") == 1
    assert (keys / "release-current.pem").read_bytes() == before


# --- the manifest format ----------------------------------------------------------------------
@pytest.mark.parametrize("version", ["1.2", "1.2.3.4", "v1.2.3", "1.2.3-rc1", "01.2.3", "1.02.3", "1.2.3\n", " 1.2.3", ""])
def test_versions_that_are_not_plain_numbers_are_refused(run, images, tmp_path, version):
    assert make_manifest(run, images, tmp_path / "m.json", version=version) == 1


@pytest.mark.parametrize("version", ["0.0.1", "1.0.0", "10.20.30"])
def test_plain_versions_are_accepted(run, images, tmp_path, version):
    assert make_manifest(run, images, tmp_path / "m.json", version=version) == 0


@pytest.mark.parametrize("field, value", [
    ("project", "PlonkWave"), ("project", "-plonk"), ("project", "a" * 33),
    ("chip", "esp32-s3"), ("chip", "ESP8266"),
    ("board", "M5Stack CoreS3"),
    ("released", "2026-11-29 08:00:00"), ("released", "2026-13-01T00:00:00Z"),
    ("ota_base", "http://ota.plonklab.com"),
])
def test_bad_fields_are_refused(run, images, tmp_path, field, value):
    assert make_manifest(run, images, tmp_path / "m.json", **{field: value}) == 1


def test_source_fields_go_together(run, images, tmp_path):
    assert make_manifest(run, images, tmp_path / "m.json", source_repo="PlonkWorks/PlonkWave") == 1


def test_problems_in_catches_what_hand_editing_could_break(tool, vectors):
    _, good = tool.load_manifest(vectors / "manifest.json")
    assert tool.problems_in(good) == []

    def broken(**change):
        m = json.loads(json.dumps(good))
        for path, value in change.items():
            *parents, last = path.split("__")
            target = m
            for p in parents:
                target = target[p]
            if value is KeyError:
                del target[last]
            else:
                target[last] = value
        return tool.problems_in(m)

    assert broken(schema=2)
    assert broken(schema=True)                       # a bool is not the number 1
    assert broken(ota__size=0)
    assert broken(ota__size=True)
    assert broken(ota__sha256="C0C0" + "0" * 60)     # upper case
    assert broken(factory__url=KeyError)
    assert broken(source__commit="1a09af6")          # short sha
    assert broken(source__run_id=-1)
    assert broken(notes="x" * 1001)
    assert broken(extra_field="typo")                # unknown fields are refused when making/checking
    assert broken(ota__extra="typo")
    # The URLs must be where the server serves them, under safe, different names.
    assert broken(ota__url="https://ota.plonklab.com/firmware.bin")
    assert broken(ota__url="https://ota.plonklab.com/files/freebird/1.2.3/firmware.bin")
    assert broken(ota__url="https://ota.plonklab.com/files/plonkwave/1.2.4/firmware.bin")
    assert broken(ota__url="https://ota.plonklab.com/files/plonkwave/1.2.3/fw image.bin")
    assert broken(ota__url="https://ota.plonklab.com/files/plonkwave/1.2.3/.bin")
    assert broken(ota__url="https://ota.plonklab.com/files/plonkwave/1.2.3/firmware.exe")
    assert broken(ota__url="https://ota.plonklab.com/files/plonkwave/1.2.3/factory.bin")   # same as factory's


def test_the_same_inputs_give_the_same_bytes(run, images, tmp_path):
    assert make_manifest(run, images, tmp_path / "a.json", notes="Same.") == 0
    assert make_manifest(run, images, tmp_path / "b.json", notes="Same.") == 0
    assert (tmp_path / "a.json").read_bytes() == (tmp_path / "b.json").read_bytes()


def test_urls_follow_the_files_layout(tool, run, images, tmp_path):
    assert make_manifest(run, images, tmp_path / "m.json") == 0
    _, m = tool.load_manifest(tmp_path / "m.json")
    # Each URL ends in the given file's own name.
    assert m["ota"]["url"] == "https://ota.plonklab.com/files/plonkwave/1.4.0/PlonkWave-Launcher-1.4.0.bin"
    assert m["factory"]["url"] == "https://flash.plonklab.com/files/plonkwave/1.4.0/PlonkWave-factory-1.4.0.bin"


def test_a_file_name_that_isnt_safe_in_a_url_is_refused(run, images, tmp_path):
    spaced = tmp_path / "my image.bin"
    spaced.write_bytes(b"x")
    assert make_manifest(run, (spaced, images[1]), tmp_path / "m.json") == 1
    assert not (tmp_path / "m.json").exists()


def test_two_images_with_the_same_name_are_refused(run, images, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    twin = other / images[1].name
    twin.write_bytes(b"x")
    assert make_manifest(run, (twin, images[1]), tmp_path / "m.json") == 1


def test_verify_finds_the_images_by_the_names_the_manifest_gives(run, keys, release, images, tmp_path):
    manifest, sig = release
    pub = keys / "release-current.pub.pem"
    assert verify(run, manifest, sig, pub, images=tmp_path) == 0
    images[0].write_bytes(os.urandom(4096))            # same name, different bytes
    assert verify(run, manifest, sig, pub, images=tmp_path) == 1
    images[0].unlink()                                 # missing
    assert verify(run, manifest, sig, pub, images=tmp_path) == 1


def test_image_file_names_follow_the_rule_and_refuse_a_wrong_name(tool):
    from plonkmanifest import image_file_names
    assert image_file_names("PlonkWave", "plonkwave", "1.0.2") == {
        "factory": "PlonkWave-factory-1.0.2.bin", "ota": "PlonkWave-Launcher-1.0.2.bin"}
    for name in ("Freebird", "Plonk_Wave", "", None, "PlonkWave/../x"):
        with pytest.raises(ValueError):
            image_file_names(name, "plonkwave", "1.0.2")
    with pytest.raises(ValueError):
        image_file_names("PlonkWave", "plonkwave", "1.0.2-rc1")
