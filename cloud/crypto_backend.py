"""Identify the AES-IGE implementation actually selected by Telethon."""
from telethon.crypto import aes


def crypto_backend():
    if aes.cryptg is not None:
        return 'cryptg'
    if aes.libssl.encrypt_ige is not None and aes.libssl.decrypt_ige is not None:
        return 'libssl'
    return 'pyaes'
