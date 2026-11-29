"""
The test vectors in tests/vectors/, checked by two independent implementations:

  1. tools/plonk-release (which calls the openssl command), and
  2. Python's `cryptography` library (what the PlonkFlash server will use).

Both must give exactly the outcome cases.json expects. The device (mbedTLS) checks the same files
in PlonkOTA, which closes the loop: three implementations, one answer.
"""
import json

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from conftest import VECTORS

CASES = json.loads((VECTORS / "cases.json").read_text())["cases"]


def verifies_with_cryptography(manifest_path, sig_path, pubkey_paths):
    """Independent check: True if ANY of the keys verifies the signature over the exact bytes."""
    data, sig = manifest_path.read_bytes(), sig_path.read_bytes()
    for path in pubkey_paths:
        key = load_pem_public_key(path.read_bytes())
        assert isinstance(key.curve, ec.SECP256R1), f"{path.name} isn't P-256"
        try:
            key.verify(sig, data, ec.ECDSA(hashes.SHA256()))
            return True
        except InvalidSignature:
            continue
    return False


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case_with_cryptography(case):
    result = verifies_with_cryptography(VECTORS / case["manifest"], VECTORS / case["signature"],
                                        [VECTORS / k for k in case["pubkeys"]])
    assert result == (case["expect"] == "valid")


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_case_with_the_tool(case, run):
    argv = ["verify", "--manifest", VECTORS / case["manifest"], "--sig", VECTORS / case["signature"]]
    for key in case["pubkeys"]:
        argv += ["--pubkey", VECTORS / key]
    assert run(*argv) == (0 if case["expect"] == "valid" else 1)


def test_the_images_match_the_manifest(run):
    assert run("verify", "--manifest", VECTORS / "manifest.json", "--sig", VECTORS / "manifest.sig",
               "--pubkey", VECTORS / "test-signing.pub.pem",
               "--ota", VECTORS / "firmware.bin", "--factory", VECTORS / "factory.bin") == 0


def test_the_signing_key_fingerprint_is_the_one_on_record(tool):
    on_record = json.loads((VECTORS / "cases.json").read_text())["signing_key_fingerprint"]
    assert tool.fingerprint(str(VECTORS / "test-signing.pub.pem")) == on_record


def test_the_vector_manifest_is_valid_and_canonical(tool):
    raw, manifest = tool.load_manifest(VECTORS / "manifest.json")
    assert tool.problems_in(manifest) == []
    assert tool.manifest_bytes(manifest) == raw       # exactly what make-manifest writes


def test_there_is_no_private_key_in_the_vectors():
    for path in VECTORS.iterdir():
        if path.is_file():
            assert b"PRIVATE KEY" not in path.read_bytes() or path.name == "make-vectors.sh", path.name
