import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.build_local_package import application_config


class PrivatePackageTests(unittest.TestCase):
    def test_packaging_whitelists_application_keys_and_excludes_cloud_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'private.env'
            path.write_text('TELEGRAM_API_ID=123456\nTELEGRAM_API_HASH='+('a'*32)+'\n'
                'DATABASE_URL=test-only-database-secret\nSESSION_ENCRYPTION_KEY=test-only-session-key\n'
                'BOOTSTRAP_INVITE_CODE=test-only-admin-secret\n')
            with patch.dict(os.environ,{},clear=True):
                result=application_config(path)
        self.assertEqual(set(result),{'api_id','api_hash'})
        self.assertEqual(result['api_id'],123456)
        self.assertNotIn('test-only',str(result))
