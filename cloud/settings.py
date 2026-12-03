import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from local_config import cloud_config_path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    database_url: str
    encryption_key: str
    api_id: int = 0
    api_hash: str = ''
    app_url: str = 'http://localhost:8000'
    production: bool = False
    bootstrap_code: str = ''
    signup_credits: int = 15

    def allows_origin(self, origin):
        if origin.rstrip('/') == self.app_url:
            return True
        if self.production:
            return False
        # Only development loopback aliases on the configured HTTP port.
        # Never trust Host/X-Forwarded-Host or allow arbitrary local ports.
        try:
            source, target = urlsplit(origin), urlsplit(self.app_url)
            loopback = {'localhost', '127.0.0.1', '::1'}
            return (source.scheme == target.scheme == 'http'
                and source.hostname in loopback and target.hostname in loopback
                and (source.port or 80) == (target.port or 80)
                and source.username is None and source.password is None
                and source.path in ('', '/') and not source.query and not source.fragment)
        except ValueError:
            return False

    @classmethod
    def load(cls, *, worker=False):
        # Secrets da Vercel sao injetados no ambiente; nunca ler arquivos do repo.
        if not os.getenv('VERCEL') and os.getenv('APP_ENV') != 'production':
            load_dotenv(cloud_config_path())
        database_url = (os.getenv('WORKER_DATABASE_URL') if worker else None) or os.getenv('DATABASE_URL', '')
        key = os.getenv('SESSION_ENCRYPTION_KEY', '')
        if not database_url or not key:
            raise ValueError('Configure DATABASE_URL e SESSION_ENCRYPTION_KEY no ambiente do servidor.')
        Fernet(key.encode())  # Falha cedo, sem imprimir o valor.
        production = os.getenv('VERCEL_ENV') == 'production' or os.getenv('APP_ENV') == 'production'
        app_url = os.getenv('PUBLIC_APP_URL', 'http://localhost:8000').rstrip('/')
        if production and not app_url.startswith('https://'):
            raise ValueError('PUBLIC_APP_URL deve usar HTTPS em producao.')
        if production and not database_url.startswith(('postgres://', 'postgresql://', 'postgresql+psycopg://')):
            raise ValueError('Use PostgreSQL persistente em producao.')
        return cls(database_url, key, int(os.getenv('TELEGRAM_API_ID', '0')),
                   os.getenv('TELEGRAM_API_HASH', ''), app_url, production,
                   os.getenv('BOOTSTRAP_INVITE_CODE', ''),
                   int(os.getenv('SIGNUP_TRIAL_CREDITS', '15')))
