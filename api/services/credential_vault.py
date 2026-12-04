import os

from cryptography.fernet import Fernet
from flask import g
from sqlalchemy import text

_fernet = None


def _get_fernet():
    global _fernet
    if _fernet is not None:
        return _fernet

    key = os.environ.get("SEA_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError(
            "SEA_ENCRYPTION_KEY environment variable is required. "
            "Generate with: python -c \"from cryptography.fernet import Fernet; "
            "print(Fernet.generate_key().decode())\""
        )

    _fernet = Fernet(key.encode() if isinstance(key, str) else key)
    return _fernet


def _encrypt(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode()).decode()


def _decrypt(ciphertext: str) -> str:
    return _get_fernet().decrypt(ciphertext.encode()).decode()


def encrypt_string(plaintext: str) -> str:
    if not isinstance(plaintext, str) or not plaintext:
        raise ValueError("encrypt_string requires a non-empty string")
    return _encrypt(plaintext)


def decrypt_string(ciphertext: str) -> str:
    if not isinstance(ciphertext, str) or not ciphertext:
        raise ValueError("decrypt_string requires a non-empty string")
    return _decrypt(ciphertext)


def store_credential(connector_name: str, warehouse_id: int, key: str, plaintext_value: str) -> None:
    encrypted = _encrypt(plaintext_value)
    g.db.execute(
        text("""
            INSERT INTO connector_credentials (connector_name, warehouse_id, credential_key, encrypted_value)
            VALUES (:name, :wid, :key, :val)
            ON CONFLICT (connector_name, warehouse_id, credential_key)
            DO UPDATE SET encrypted_value = :val, updated_at = NOW()
        """),
        {"name": connector_name, "wid": warehouse_id, "key": key, "val": encrypted},
    )


def get_credential(connector_name: str, warehouse_id: int, key: str) -> str | None:
    row = g.db.execute(
        text("""
            SELECT encrypted_value FROM connector_credentials
            WHERE connector_name = :name AND warehouse_id = :wid AND credential_key = :key
        """),
        {"name": connector_name, "wid": warehouse_id, "key": key},
    ).fetchone()
    if not row:
        return None
    return _decrypt(row.encrypted_value)


def get_all_credentials(connector_name: str, warehouse_id: int) -> dict:
    rows = g.db.execute(
        text("""
            SELECT credential_key, encrypted_value FROM connector_credentials
            WHERE connector_name = :name AND warehouse_id = :wid
        """),
        {"name": connector_name, "wid": warehouse_id},
    ).fetchall()
    return {row.credential_key: _decrypt(row.encrypted_value) for row in rows}


def delete_credential(connector_name: str, warehouse_id: int, key: str) -> None:
    g.db.execute(
        text("""
            DELETE FROM connector_credentials
            WHERE connector_name = :name AND warehouse_id = :wid AND credential_key = :key
        """),
        {"name": connector_name, "wid": warehouse_id, "key": key},
    )


def delete_all_credentials(connector_name: str, warehouse_id: int) -> None:
    g.db.execute(
        text("""
            DELETE FROM connector_credentials
            WHERE connector_name = :name AND warehouse_id = :wid
        """),
        {"name": connector_name, "wid": warehouse_id},
    )


def get_all_credentials_standalone(connector_name: str, warehouse_id: int) -> dict:
    import models.database as db

    session = db.SessionLocal()
    try:
        rows = session.execute(
            text("""
                SELECT credential_key, encrypted_value FROM connector_credentials
                WHERE connector_name = :name AND warehouse_id = :wid
            """),
            {"name": connector_name, "wid": warehouse_id},
        ).fetchall()
        return {row.credential_key: _decrypt(row.encrypted_value) for row in rows}
    finally:
        session.close()
