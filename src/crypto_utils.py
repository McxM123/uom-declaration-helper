import os
import base64
import hashlib
import secrets
from typing import Tuple

from Crypto.Cipher import AES


def derive_key(machine_sid: str, passphrase: str) -> bytes:
    combined = f"{machine_sid}:{passphrase}".encode("utf-8")
    return hashlib.sha256(combined).digest()


def encrypt_aes_gcm(plaintext: str, key: bytes) -> Tuple[str, str, str]:
    nonce = secrets.token_bytes(12)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext.encode("utf-8"))
    return (
        base64.b64encode(ciphertext).decode("ascii"),
        base64.b64encode(nonce).decode("ascii"),
        base64.b64encode(tag).decode("ascii"),
    )


def decrypt_aes_gcm(ciphertext_b64: str, nonce_b64: str, tag_b64: str, key: bytes) -> str:
    ciphertext = base64.b64decode(ciphertext_b64)
    nonce = base64.b64decode(nonce_b64)
    tag = base64.b64decode(tag_b64)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    plaintext = cipher.decrypt_and_verify(ciphertext, tag)
    return plaintext.decode("utf-8")


def get_machine_sid() -> str:
    try:
        import win32security
        sid = win32security.GetTokenInformation(
            win32security.OpenProcessToken(win32security.GetCurrentProcess(), win32security.TOKEN_QUERY),
            win32security.TokenUser,
        )[0]
        return win32security.ConvertSidToStringSid(sid)
    except Exception:
        return hashlib.sha256(os.environ.get("COMPUTERNAME", "unknown").encode()).hexdigest()[:32]
