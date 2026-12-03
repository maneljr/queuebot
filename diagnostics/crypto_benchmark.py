"""Offline synthetic AES-IGE benchmark. Never connects to Telegram."""
import argparse
import json
import os
import platform
import time

import telethon
from telethon.crypto import aes
from .analyze import distribution
from cloud.crypto_backend import crypto_backend


def benchmark(iterations):
    key,iv=os.urandom(32),os.urandom(32)
    rows=[]
    for size in (128,512,2048):
        plaintext=os.urandom(size)
        ciphertext=aes.AES.encrypt_ige(plaintext,key,iv)
        assert aes.AES.decrypt_ige(ciphertext,key,iv)==plaintext
        encrypt,decrypt=[],[]
        for _ in range(iterations):
            start=time.perf_counter_ns()
            ciphertext=aes.AES.encrypt_ige(plaintext,key,iv)
            middle=time.perf_counter_ns()
            aes.AES.decrypt_ige(ciphertext,key,iv)
            end=time.perf_counter_ns()
            encrypt.append((middle-start)/1e6)
            decrypt.append((end-middle)/1e6)
        rows.append(dict(bytes=size,encrypt_ms=distribution(encrypt),decrypt_ms=distribution(decrypt)))
    return dict(kind='synthetic_offline_crypto',python=platform.python_version(),
        telethon=telethon.__version__,crypto_backend=crypto_backend(),samples=rows,
        limitation='Nao mede rede, abertura de grupo, carga real ou posicao. Chave, IV e dados sao sinteticos e nao sao exportados.')


def main():
    parser=argparse.ArgumentParser(description='Mede custo local de criptografia com dados sinteticos, sem conexao de rede.')
    parser.add_argument('--iterations',type=int,default=200)
    parser.add_argument('--compare-python',action='store_true',help='Compara a extensao atual com a referencia Python, apenas neste processo offline.')
    args=parser.parse_args()
    if not 10<=args.iterations<=10000:
        parser.error('Use de 10 a 10000 iteracoes.')
    current=benchmark(args.iterations)
    if args.compare_python:
        native, encrypt, decrypt = aes.cryptg, aes.libssl.encrypt_ige, aes.libssl.decrypt_ige
        try:
            aes.cryptg = aes.libssl.encrypt_ige = aes.libssl.decrypt_ige = None
            reference=benchmark(args.iterations)
        finally:
            aes.cryptg, aes.libssl.encrypt_ige, aes.libssl.decrypt_ige = native, encrypt, decrypt
        current={'kind':'synthetic_offline_crypto_comparison','current':current,'python_reference':reference}
    print(json.dumps(current,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
