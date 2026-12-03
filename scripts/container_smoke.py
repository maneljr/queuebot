"""Offline smoke test for the built web image. No real credentials or network."""
import sys
sys.path.insert(0, '/app')

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from cloud.api import create_app
from cloud.crypto_backend import crypto_backend
from cloud.database import Database
from cloud.settings import Settings

assert crypto_backend() == 'cryptg'
key=Fernet.generate_key().decode()
db=Database('sqlite:///:memory:',key)
db.initialize()
code='test-only-admin-'+'x'*32
db.bootstrap(code)
settings=Settings('sqlite:///:memory:',key,app_url='https://example.com',production=True)
try:
    with TestClient(create_app(settings,db),base_url='https://example.com') as client:
        for path in ('/', '/assets/app.js', '/assets/admin.js', '/assets/style.css'):
            response=client.get(path)
            assert response.status_code==200, path
            assert response.headers['X-Frame-Options']=='DENY'
            assert 'frame-ancestors' in response.headers['Content-Security-Policy']
        assert client.get('/painel',follow_redirects=False).status_code==303
        access=client.post('/api/access',json={'code':code},headers={
            'Origin':'https://example.com','X-Queuebot-Action':'1'})
        assert access.status_code==200
        assert client.get('/painel').status_code==200
        assert client.get('/api/admin/overview').status_code==200
    print('Offline smoke check passed: assets, protected panel, API and native crypto.')
finally:
    db.engine.dispose()
