"""Versioned, optional consent for retaining the verified account phone for future offers."""
import re

CONSENT_VERSION = '2026-11-30-v1'
CONSENT_TEXT = 'Autorizo o Queuebot a guardar meu número para enviar novidades e ofertas no futuro.'


def verified_phone(value):
    if not isinstance(value, str):
        return None
    digits = value.removeprefix('+')
    return '+' + digits if re.fullmatch(r'[0-9]{7,15}', digits) else None
