import pytest
from src.crypto_utils import derive_key, encrypt_aes_gcm, decrypt_aes_gcm


def test_derive_key_deterministic():
    k1 = derive_key("sid123", "pass")
    k2 = derive_key("sid123", "pass")
    assert k1 == k2
    assert len(k1) == 32


def test_encrypt_decrypt():
    key = derive_key("sid", "pw")
    plaintext = "hello world 你好"
    c, n, t = encrypt_aes_gcm(plaintext, key)
    decrypted = decrypt_aes_gcm(c, n, t, key)
    assert decrypted == plaintext


def test_decrypt_with_wrong_key_fails():
    key = derive_key("sid", "pw")
    c, n, t = encrypt_aes_gcm("secret", key)
    bad_key = derive_key("sid", "wrong")
    with pytest.raises(Exception):
        decrypt_aes_gcm(c, n, t, bad_key)
