import hashlib
import hmac
import os
import time as _time
from dataclasses import dataclass
from typing import Any, Iterable, List, Mapping, Optional, Sequence

from cryptography.fernet import Fernet

from . import envelope as envelope_module


_fernet_cache: Optional[Fernet] = None

_PLACEHOLDER_KEYS = frozenset({
    "replace-me-with-fernet-generate-key",
})


def _get_fernet() -> Fernet:
    global _fernet_cache
    if _fernet_cache is not None:
        return _fernet_cache
    key = os.environ.get("SEA_ENCRYPTION_KEY")
    if not key or not key.strip():
        raise RuntimeError(
            "SEA_ENCRYPTION_KEY environment variable is required for the "
            "webhook dispatcher (decrypts webhook_secrets.secret_ciphertext "
            "for HMAC signing). Generate with: python -c \"from "
            "cryptography.fernet import Fernet; print(Fernet.generate_key()"
            ".decode())\""
        )
    if key.strip() in _PLACEHOLDER_KEYS:
        raise RuntimeError(
            "SEA_ENCRYPTION_KEY is set to the .env.example placeholder "
            "value; a deployment with this value would Fernet-decrypt with "
            "garbage and HMAC-sign to a value no consumer can reconstruct. "
            "Generate a real key with: python -c \"from cryptography.fernet "
            "import Fernet; print(Fernet.generate_key().decode())\""
        )
    _fernet_cache = Fernet(key.encode() if isinstance(key, str) else key)
    return _fernet_cache


def _decrypt(ciphertext: bytes) -> bytes:
    return _get_fernet().decrypt(ciphertext)


class SecretMaterial:

    __slots__ = ("_plaintext", "generation")

    def __init__(self, plaintext: bytes, generation: int):
        if generation not in (1, 2):
            raise ValueError(
                f"SecretMaterial.generation must be 1 or 2, got {generation}"
            )
        if not isinstance(plaintext, (bytes, bytearray, memoryview)):
            raise TypeError(
                f"SecretMaterial.plaintext must be bytes-like, got "
                f"{type(plaintext).__name__}"
            )
        self._plaintext = bytes(plaintext)
        self.generation = generation

    def __repr__(self) -> str:
        return f"<SecretMaterial generation={self.generation}>"

    def __str__(self) -> str:
        raise TypeError(
            "SecretMaterial cannot be converted to string; access plaintext "
            "via bytes(secret) inside signing.py only"
        )

    def __bytes__(self) -> bytes:
        return self._plaintext

    _PICKLE_REFUSAL = (
        "SecretMaterial is not picklable; access plaintext via "
        "bytes(secret) inside signing.py only"
    )

    def __reduce_ex__(self, protocol):
        raise TypeError(self._PICKLE_REFUSAL)

    def __reduce__(self):
        raise TypeError(self._PICKLE_REFUSAL)

    def __getstate__(self):
        raise TypeError(self._PICKLE_REFUSAL)

    def __setstate__(self, state):
        raise TypeError(self._PICKLE_REFUSAL)


def _row_value(row, position: int, key: str):
    if hasattr(row, "keys") and key in row.keys():
        return row[key]
    return row[position]


def load_secret_for_signing(cur, subscription_id: str) -> SecretMaterial:
    cur.execute(
        "SELECT generation, secret_ciphertext FROM webhook_secrets "
        "WHERE subscription_id = %s AND generation = 1 "
        "FOR SHARE",
        (str(subscription_id),),
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(
            f"no primary (generation=1) secret found for subscription "
            f"{subscription_id}; the dispatcher cannot sign without one"
        )
    generation = int(_row_value(row, 0, "generation"))
    ciphertext = bytes(_row_value(row, 1, "secret_ciphertext"))
    plaintext = _decrypt(ciphertext)
    return SecretMaterial(plaintext, generation=generation)


def load_all_active_secrets(cur, subscription_id: str) -> List[SecretMaterial]:
    cur.execute(
        "SELECT generation, secret_ciphertext FROM webhook_secrets "
        "WHERE subscription_id = %s "
        "  AND (expires_at IS NULL OR expires_at > NOW()) "
        "ORDER BY generation",
        (str(subscription_id),),
    )
    rows = cur.fetchall()
    out: List[SecretMaterial] = []
    for row in rows:
        generation = int(_row_value(row, 0, "generation"))
        ciphertext = bytes(_row_value(row, 1, "secret_ciphertext"))
        out.append(SecretMaterial(_decrypt(ciphertext), generation=generation))
    return out


def compute_signature(timestamp: int, body: bytes, secret: SecretMaterial) -> str:
    canonical = f"{timestamp}.".encode("ascii") + body
    digest = hmac.new(bytes(secret), canonical, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(
    timestamp: int,
    body: bytes,
    given_signature: str,
    candidate_secrets: Sequence[SecretMaterial],
) -> Optional[int]:
    for secret in candidate_secrets:
        expected = compute_signature(timestamp, body, secret)
        if hmac.compare_digest(expected, given_signature):
            return secret.generation
    return None


@dataclass(frozen=True, eq=False)
class SignedRequest:

    body: bytes
    signature: str
    timestamp: int
    secret_generation: int


def sign_request(
    envelope: Mapping[str, Any],
    secret: SecretMaterial,
    timestamp: Optional[int] = None,
) -> SignedRequest:
    body = envelope_module.serialize_envelope(envelope)
    ts = timestamp if timestamp is not None else int(_time.time())
    signature = compute_signature(ts, body, secret)
    return SignedRequest(
        body=body,
        signature=signature,
        timestamp=ts,
        secret_generation=secret.generation,
    )
