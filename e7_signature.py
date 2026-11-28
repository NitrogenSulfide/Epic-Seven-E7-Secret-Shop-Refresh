"""Pure-Python Ed25519 (RFC 8032) and minisign signature support.

Standard library only (``hashlib`` and ``base64``); no ``cryptography`` or
``nacl``.  This module is meant to be bundled into a PyInstaller application
to verify signed update zips and used by a release tool to sign them.

Point arithmetic uses extended homogeneous coordinates (X, Y, Z, T) with plain
Python integers.  Verification uses the *cofactorless* equation from RFC 8032
section 5.1.7, step 3::

    [S]B == R + [k]A

where ``k = SHA-512(R || A || M) mod L``.  Both sides are compared in
projective coordinates (``X1*Z2 == X2*Z1`` and ``Y1*Z2 == Y2*Z1``), which is
exactly equivalent to comparing the canonical 32-byte encodings because point
decoding is strict (it rejects ``y >= p`` and points that do not decode to a
curve point).  RFC 8032 states that it is sufficient (but not required) to use
the cofactored check ``[8][S]B == [8]R + [8][k]A``; with strict decoding the
two checks accept the same inputs, so the cofactorless check is used.
"""

import base64
import hashlib

__all__ = [
    "KEY_ID_SIZE",
    "SignatureError",
    "public_key",
    "sign",
    "verify",
    "encode_public_key",
    "decode_public_key",
    "file_digest",
    "make_signature",
    "verify_signature",
]

KEY_ID_SIZE = 8

# Ed25519 field prime and group order (RFC 8032 section 5.1).
P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
# Twisted Edwards curve constant d = -121665/121666 (mod P).
D = -121665 * pow(121666, P - 2, P) % P
# sqrt(-1) mod P, used when computing square roots because P == 5 (mod 8).
_SQRT_M1 = pow(2, (P - 1) // 4, P)


class SignatureError(ValueError):
    """Raised for malformed minisign keys/signatures and failed verification."""


# ---------------------------------------------------------------------------
# Point arithmetic in extended homogeneous coordinates.
# ---------------------------------------------------------------------------

_IDENTITY = (0, 1, 1, 0)  # x = 0, y = 1, z = 1, t = 0


def _point_add(p1, p2):
    """Unified addition for a = -1 twisted Edwards curves (RFC 8032 5.1.4)."""
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % P
    b = (y1 + x1) * (y2 + x2) % P
    c = (2 * D * t1 % P) * t2 % P
    d = (2 * z1 % P) * z2 % P
    e = (b - a) % P
    f = (d - c) % P
    g = (d + c) % P
    h = (b + a) % P
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _point_double(p):
    """Point doubling (RFC 8032 5.1.4)."""
    x1, y1, z1, _ = p
    a = x1 * x1 % P
    b = y1 * y1 % P
    c = 2 * z1 * z1 % P
    h = (a + b) % P
    e = (h - (x1 + y1) * (x1 + y1)) % P
    g = (a - b) % P
    f = (c + g) % P
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _scalar_mult(k, point):
    """Double-and-add scalar multiplication."""
    acc = _IDENTITY
    addend = point
    while k:
        if k & 1:
            acc = _point_add(acc, addend)
        addend = _point_double(addend)
        k >>= 1
    return acc


def _sqrt(a):
    """Square root of ``a`` mod P, or None if ``a`` is a non-residue.

    Uses the standard algorithm for primes congruent to 5 mod 8.
    """
    x = pow(a, (P + 3) // 8, P)
    if x * x % P != a:
        x = x * _SQRT_M1 % P
        if x * x % P != a:
            return None
    return x


def _encode_point(point):
    """Canonical 32-byte encoding of a projective point (RFC 8032 5.1.2)."""
    x, y, z, _ = point
    zi = pow(z, P - 2, P)
    x = x * zi % P
    y = y * zi % P
    out = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        out[31] |= 0x80
    return bytes(out)


def _decode_point(s):
    """Decode a 32-byte point, returning (X, Y, Z, T) or None if invalid."""
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= P:
        return None
    y2 = y * y % P
    # Recover x from the curve equation: x^2 = (y^2 - 1) / (d*y^2 + 1).
    x2 = (y2 - 1) * pow((D * y2 + 1) % P, P - 2, P) % P
    x = _sqrt(x2)
    if x is None:
        return None
    if sign and x == 0:
        return None
    if (x & 1) != sign:
        x = P - x
    return (x, y, 1, x * y % P)


def _point_equal(p1, p2):
    """Test projective point equality without modular inversions."""
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return (x1 * z2 % P == x2 * z1 % P) and (y1 * z2 % P == y2 * z1 % P)


# The standard Ed25519 base point, in canonical encoding.
_BASE_ENCODING = bytes.fromhex(
    "5866666666666666666666666666666666666666666666666666666666666666"
)
B = _decode_point(_BASE_ENCODING)


# ---------------------------------------------------------------------------
# Ed25519 (RFC 8032 section 5.1)
# ---------------------------------------------------------------------------

def _as_bytes(value, name="value"):
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, bytes):
        return value
    raise ValueError("%s must be bytes" % name)


def _clamp_scalar(h):
    """Derive the clamped little-endian scalar ``a`` from SHA-512(seed)."""
    a = bytearray(h[:32])
    a[0] &= 248
    a[31] &= 63
    a[31] |= 64
    return int.from_bytes(a, "little")


def public_key(seed):
    """Return the 32-byte public key for a 32-byte secret seed."""
    seed = _as_bytes(seed, "seed")
    if len(seed) != 32:
        raise ValueError("seed must be 32 bytes")
    h = hashlib.sha512(seed).digest()
    a = _clamp_scalar(h)
    return _encode_point(_scalar_mult(a, B))


def sign(seed, message):
    """Return the deterministic 64-byte RFC 8032 Ed25519 signature."""
    seed = _as_bytes(seed, "seed")
    if len(seed) != 32:
        raise ValueError("seed must be 32 bytes")
    message = _as_bytes(message, "message")
    h = hashlib.sha512(seed).digest()
    a = _clamp_scalar(h)
    prefix = h[32:]
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % L
    R = _encode_point(_scalar_mult(r, B))
    A = _encode_point(_scalar_mult(a, B))
    k = int.from_bytes(hashlib.sha512(R + A + message).digest(), "little") % L
    S = (r + k * a) % L
    return R + S.to_bytes(32, "little")


def verify(public, message, signature):
    """Verify an Ed25519 signature; never raises, returns False on any bad input.

    Accepts any input type/length.  Returns False for wrong lengths,
    non-canonical point encodings (``y >= p``), points that do not decode,
    ``S >= L`` or a failing verification equation.
    """
    try:
        pub = bytes(public)
        msg = bytes(message)
        sig = bytes(signature)
    except Exception:
        return False
    if len(pub) != 32 or len(sig) != 64:
        return False
    A = _decode_point(pub)
    if A is None:
        return False
    R = _decode_point(sig[:32])
    if R is None:
        return False
    S = int.from_bytes(sig[32:], "little")
    if S >= L:
        return False
    k = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % L
    lhs = _scalar_mult(S, B)
    rhs = _point_add(R, _scalar_mult(k, A))
    return _point_equal(lhs, rhs)


# ---------------------------------------------------------------------------
# minisign format (prehashed "ED" algorithm only)
# ---------------------------------------------------------------------------

def encode_public_key(key_id, public):
    """Return the two-line minisign public key text for (key_id, public)."""
    key_id = _as_bytes(key_id, "key_id")
    public = _as_bytes(public, "public")
    if len(key_id) != KEY_ID_SIZE:
        raise ValueError("key_id must be %d bytes" % KEY_ID_SIZE)
    if len(public) != 32:
        raise ValueError("public key must be 32 bytes")
    keyid_hex = key_id.hex().upper()
    b64 = base64.b64encode(b"Ed" + key_id + public).decode("ascii")
    return "untrusted comment: minisign public key %s\n%s\n" % (keyid_hex, b64)


def decode_public_key(text):
    """Parse a minisign public key; returns ``(key_id, public)``.

    Accepts the two-line text or just the base64 line.  Raises
    :class:`SignatureError` unless the algorithm is ``b"Ed"`` and the decoded
    length is exactly 42 bytes.
    """
    if not isinstance(text, str):
        raise SignatureError("public key must be text")
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if ln]
    if not lines:
        raise SignatureError("empty public key")
    if len(lines) == 1:
        b64 = lines[0]
    elif len(lines) == 2:
        if not lines[0].startswith("untrusted comment: minisign public key "):
            raise SignatureError("missing public key comment")
        b64 = lines[1]
    else:
        raise SignatureError("public key must have one or two lines")
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        raise SignatureError("public key is not valid base64")
    if len(raw) != 42 or raw[:2] != b"Ed":
        raise SignatureError("public key is not a minisign Ed25519 key")
    return raw[2:10], raw[10:42]


def file_digest(path, chunk=1 << 20):
    """Streaming BLAKE2b-512 (64-byte) digest of a file."""
    if chunk < 1:
        raise ValueError("chunk must be positive")
    h = hashlib.blake2b(digest_size=64)
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.digest()


def make_signature(seed, key_id, digest, trusted_comment,
                   untrusted_comment="signature from e7 release tool"):
    """Create a minisign "ED" signature over a 64-byte precomputed digest.

    Returns the four-line signature text (three content lines plus the
    trailing newline, as specified).  Comments containing ``\\r`` or ``\\n``
    are rejected with :class:`ValueError`.
    """
    seed = _as_bytes(seed, "seed")
    key_id = _as_bytes(key_id, "key_id")
    digest = _as_bytes(digest, "digest")
    if len(seed) != 32:
        raise ValueError("seed must be 32 bytes")
    if len(key_id) != KEY_ID_SIZE:
        raise ValueError("key_id must be %d bytes" % KEY_ID_SIZE)
    if len(digest) != 64:
        raise ValueError("digest must be 64 bytes")
    for name, value in (("trusted_comment", trusted_comment),
                        ("untrusted_comment", untrusted_comment)):
        if not isinstance(value, str):
            raise ValueError("%s must be text" % name)
        if "\r" in value or "\n" in value:
            raise ValueError("%s must be a single line" % name)

    file_sig = sign(seed, digest)
    sig_line = base64.b64encode(b"ED" + key_id + file_sig).decode("ascii")
    global_sig = sign(seed, file_sig + trusted_comment.encode("utf-8"))
    global_line = base64.b64encode(global_sig).decode("ascii")
    return ("untrusted comment: %s\n%s\ntrusted comment: %s\n%s\n"
            % (untrusted_comment, sig_line, trusted_comment, global_line))


def verify_signature(public_key_text, digest, signature_text):
    """Verify a minisign "ED" signature; return the trusted comment.

    Raises :class:`SignatureError` with a short English reason on any failure.
    """
    if not isinstance(public_key_text, str):
        raise SignatureError("public key must be text")
    if not isinstance(signature_text, str):
        raise SignatureError("signature must be text")
    if len(signature_text) > 4096:
        raise SignatureError("signature text is too long")
    key_id, public = decode_public_key(public_key_text)

    if not isinstance(digest, (bytes, bytearray)):
        raise SignatureError("digest must be bytes")
    digest = bytes(digest)
    if len(digest) != 64:
        raise SignatureError("digest must be 64 bytes")

    text = signature_text
    if text.endswith("\n"):
        text = text[:-1]
    lines = text.split("\n")
    if len(lines) != 4:
        raise SignatureError("signature must have exactly 4 lines")
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in lines]
    untrusted_line, sig_line, trusted_line, global_line = lines

    if not untrusted_line.startswith("untrusted comment: "):
        raise SignatureError("missing untrusted comment")
    if not trusted_line.startswith("trusted comment: "):
        raise SignatureError("missing trusted comment")
    trusted_comment = trusted_line[len("trusted comment: "):]

    try:
        sig_raw = base64.b64decode(sig_line, validate=True)
        global_raw = base64.b64decode(global_line, validate=True)
    except Exception:
        raise SignatureError("signature is not valid base64")

    if len(sig_raw) != 74:
        raise SignatureError("signature line must decode to 74 bytes")
    if sig_raw[:2] != b"ED":
        raise SignatureError("signature must use the ED algorithm")
    if sig_raw[2:10] != key_id:
        raise SignatureError("signature key id does not match the public key")
    file_sig = sig_raw[10:74]

    if len(global_raw) != 64:
        raise SignatureError("global signature must be 64 bytes")

    if not verify(public, digest, file_sig):
        raise SignatureError("file signature is invalid")
    if not verify(public, file_sig + trusted_comment.encode("utf-8"), global_raw):
        raise SignatureError("global signature is invalid")

    return trusted_comment
