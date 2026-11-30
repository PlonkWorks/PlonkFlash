"""
TOTP, the six-digit codes from an authenticator app (RFC 6238), in the standard library.

    code = HMAC-SHA1(secret, time step) → 31 bits → last 6 decimal digits
    time step = seconds since 1970 // 30

Every authenticator app speaks exactly this (SHA-1, 6 digits, 30 seconds), so we use nothing else.
A code is accepted one step early or late as well, because phone clocks drift. A code is never
accepted twice: the caller stores the step it matched (users.totp_last_step) and passes it back
next time, and only LATER steps count.
"""
import base64
import hashlib
import hmac
import secrets
import struct
import time
import urllib.parse

STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1          # also accept the code just before and just after this one
ISSUER = "PlonkFlash"    # the name the authenticator app shows next to the code


def new_secret() -> str:
    """160 random bits (RFC 4226's recommended size), in base32, the form apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def code_at(secret_b32: str, step: int) -> str:
    key = base64.b32decode(secret_b32, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F                                    # RFC 4226 "dynamic truncation"
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def matching_step(secret_b32: str, code: str, last_used_step: int, now: float | None = None) -> int | None:
    """The time step this code belongs to, or None if it's wrong, too old, or already used.
    Store the returned step as the new last_used_step."""
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    here = current_step(now)
    for step in range(here - DRIFT_STEPS, here + DRIFT_STEPS + 1):
        if step > last_used_step and hmac.compare_digest(code_at(secret_b32, step), code):
            return step
    return None


def setup_uri(secret_b32: str, account_name: str) -> str:
    """What the QR code holds: otpauth://totp/PlonkFlash:merry?secret=…&issuer=PlonkFlash"""
    # A literal ":" between issuer and name: the spec allows "%3A" too, but not every app reads it.
    label = urllib.parse.quote(f"{ISSUER}:{account_name}", safe=":")
    return f"otpauth://totp/{label}?secret={secret_b32}&issuer={ISSUER}"
