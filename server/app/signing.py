"""
Release signatures, checked with `cryptography` (ECDSA P-256 / SHA-256, DER, over the exact
manifest bytes; docs/MANIFEST.md). The server only ever holds PUBLIC keys: it can check a release,
never make one.
"""
import hashlib
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class TrustedKey:
    def __init__(self, path: Path):
        key = serialization.load_pem_public_key(Path(path).read_bytes())
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError(f"{path} is not a P-256 public key")
        self.key = key
        self.path = Path(path)
        der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        # The same fingerprint tools/plonk-release prints and docs/KEYS.md records.
        self.fingerprint = "SHA256:" + hashlib.sha256(der).hexdigest()

    def verifies(self, data: bytes, signature: bytes) -> bool:
        try:
            self.key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
            return True
        except InvalidSignature:
            return False


def load_trusted_keys(paths) -> list:
    keys = [TrustedKey(p) for p in paths]
    if not keys:
        raise ValueError("no trusted release keys configured: nothing could ever be published")
    return keys


def signed_by(keys, data: bytes, signature: bytes):
    """The first trusted key that verifies the signature, or None."""
    return next((k for k in keys if k.verifies(data, signature)), None)
