"""Cryptography helpers.

* SecretBox      : Fernet (AES-128-CBC + HMAC-SHA256) encrypts device secrets and backups at rest.
* Device signing : HMAC-SHA256 over a canonical request string (same scheme as the SmartBin Pro bin).
* Hash chain     : every audit entry commits to the previous one, so edits or deletions are detectable.

Device request signature (headers X-Device-Id, X-Timestamp, X-Nonce, X-Signature):
    HMAC-SHA256(key, "<device>\\n<ts>\\n<nonce>\\n<METHOD>\\n<path?query>\\n<sha256_hex(body)>")
    key = the ASCII text of the 64-char hex secret (NOT the decoded bytes).
The server answers with  X-Response-Signature = HMAC(key, nonce + "\\n" + sha256_hex(response body)).
"""
import base64
import hashlib
import hmac
import json

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    def __init__(self, master_key: str):
        # Derive a valid 32-byte Fernet key from whatever string the operator configured.
        digest = hashlib.sha256(("citybin-v1|" + master_key).encode()).digest()
        self._f = Fernet(base64.urlsafe_b64encode(digest))

    def seal(self, data: bytes) -> bytes:
        return self._f.encrypt(data)

    def open(self, token: bytes) -> bytes:
        try:
            return self._f.decrypt(token)
        except InvalidToken as exc:
            raise ValueError("cannot decrypt: wrong master key or corrupted data") from exc


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(secret: str) -> str:
    """Short public identifier of a secret, safe to show in the UI (not reversible)."""
    h = sha256_hex(secret.encode())[:12]
    return " ".join(h[i:i + 4] for i in range(0, 12, 4))


def canonical_string(device_id, ts, nonce, method, target, body_hash) -> str:
    return "\n".join([device_id, str(ts), nonce, method.upper(), target, body_hash])


def sign(secret: str, canonical: str) -> str:
    return hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()


def response_signature(secret: str, nonce: str, body: bytes) -> str:
    return sign(secret, nonce + "\n" + sha256_hex(body))


def safe_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# ---------------------------------------------------------------- audit hash chain
GENESIS = "0" * 64


def chain_hash(prev_hash: str, ts: int, actor: str, action: str, target: str, detail: str, result: str) -> str:
    payload = json.dumps([prev_hash, ts, actor, action, target, detail, result],
                         separators=(",", ":"), ensure_ascii=False)
    return sha256_hex(payload.encode())
