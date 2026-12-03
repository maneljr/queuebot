import os
import unittest
from unittest.mock import patch

import cryptg
from telethon.crypto import aes
from cloud.crypto_backend import crypto_backend
from diagnostics.crypto_benchmark import benchmark


class CryptoBackendTests(unittest.TestCase):
    def test_native_ciphertext_and_plaintext_match_python_reference(self):
        key,iv=os.urandom(32),os.urandom(32)
        for size in (16,128,512,2048):
            with self.subTest(bytes=size):
                data=os.urandom(size)
                with patch.object(aes,'cryptg',None),patch.object(aes.libssl,'encrypt_ige',None):
                    expected=aes.AES.encrypt_ige(data,key,iv)
                actual=cryptg.encrypt_ige(data,key,iv)
                self.assertEqual(actual,expected)
                self.assertEqual(cryptg.decrypt_ige(expected,key,iv),data)
                with patch.object(aes,'cryptg',None),patch.object(aes.libssl,'decrypt_ige',None):
                    self.assertEqual(aes.AES.decrypt_ige(actual,key,iv),data)

    def test_telethon_automatically_selects_installed_native_extension(self):
        self.assertEqual(crypto_backend(),'cryptg')
        self.assertIs(aes.cryptg,cryptg)

    def test_offline_benchmark_does_not_export_keys_or_payloads(self):
        result=benchmark(10)
        self.assertEqual(result['kind'],'synthetic_offline_crypto')
        self.assertEqual(result['crypto_backend'],'cryptg')
        self.assertEqual([r['bytes'] for r in result['samples']],[128,512,2048])
        for row in result['samples']:
            self.assertEqual(set(row),{'bytes','encrypt_ms','decrypt_ms'})
            self.assertEqual(row['encrypt_ms']['n'],10)
