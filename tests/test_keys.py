"""
The committed release public keys (keys/) must be exactly the ones on record in docs/KEYS.md.

If a .pub.pem is ever swapped (by mistake or on purpose), its fingerprint changes and this fails,
so the swap can't slip through review as "just a key file".
"""
import re

import pytest

from conftest import ROOT, VECTORS

KEYS_DOC = (ROOT / "docs" / "KEYS.md").read_text()
ON_RECORD = dict(re.findall(r"^\| `(release-[a-z]+)` \| `(SHA256:[0-9a-f]{64})` \|", KEYS_DOC, re.M))


def test_both_release_keys_are_on_record():
    assert set(ON_RECORD) == {"release-current", "release-next"}


@pytest.mark.parametrize("name", ["release-current", "release-next"])
def test_each_key_file_matches_its_recorded_fingerprint(tool, name):
    # fingerprint() also refuses anything that isn't a P-256 public key.
    assert tool.fingerprint(str(ROOT / "keys" / f"{name}.pub.pem")) == ON_RECORD[name]


def test_the_release_keys_are_not_the_test_keys(tool):
    test_keys = {tool.fingerprint(str(p)) for p in VECTORS.glob("*.pub.pem")}
    assert not test_keys & set(ON_RECORD.values())


def test_current_and_next_are_different_keys():
    assert ON_RECORD["release-current"] != ON_RECORD["release-next"]
