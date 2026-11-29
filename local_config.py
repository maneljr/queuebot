"""Arquivos locais ficam fora da pasta de codigo. Producao usa env do servidor."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def private_home():
    configured = os.getenv('QUEUEBOT_HOME')
    if configured:
        path = Path(configured).expanduser().resolve()
    elif os.getenv('LOCALAPPDATA'):
        path = (Path(os.environ['LOCALAPPDATA']) / 'Queuebot').resolve()
    else:
        path = (Path.home() / '.local' / 'share' / 'queuebot').resolve()
    if path.is_relative_to(ROOT):
        raise ValueError('QUEUEBOT_HOME deve apontar para fora da pasta do projeto.')
    return path


def cloud_config_path():
    configured = os.getenv('QUEUEBOT_CLOUD_CONFIG')
    path = Path(configured).expanduser().resolve() if configured else private_home() / 'cloud.env'
    if path.is_relative_to(ROOT):
        raise ValueError('A configuracao local deve ficar fora da pasta do projeto.')
    return path
