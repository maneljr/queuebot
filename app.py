"""Entrypoint HTTP detectado pela Vercel. O Telegram roda no Daemon separado."""
from cloud.api import create_app

app = create_app()
