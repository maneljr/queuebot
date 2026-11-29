import os
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from cloud.settings import Settings
from local_config import ROOT, private_home, cloud_config_path


class ConfigurationTests(unittest.TestCase):
    def test_production_reads_only_environment(self):
        values = {'APP_ENV':'production','VERCEL':'1',
                  'DATABASE_URL':'postgresql://example:placeholder@db.example:6543/postgres?sslmode=require',
                  'WORKER_DATABASE_URL':'postgresql://example:placeholder@db.example:5432/postgres?sslmode=require',
                  'SESSION_ENCRYPTION_KEY':Fernet.generate_key().decode(),
                  'PUBLIC_APP_URL':'https://example.vercel.app'}
        with patch.dict(os.environ,values,clear=True), patch('cloud.settings.load_dotenv') as load:
            config = Settings.load(worker=True)
            self.assertIn(':5432/',config.database_url)
            self.assertTrue(config.production)
            load.assert_not_called()

    def test_private_directory_cannot_be_inside_project(self):
        with patch.dict(os.environ,{'QUEUEBOT_HOME':str(ROOT/'private')},clear=True):
            with self.assertRaises(ValueError):
                private_home()

    def test_cloud_config_cannot_be_inside_project(self):
        with patch.dict(os.environ,{'QUEUEBOT_CLOUD_CONFIG':str(ROOT/'.env.cloud')},clear=True):
            with self.assertRaises(ValueError):
                cloud_config_path()

    def test_schema_migration_contains_all_tables_and_rls(self):
        from cloud.database import metadata
        sql=(ROOT/'supabase'/'migrations'/'20261129105856_queuebot_initial_schema.sql').read_text(encoding='utf-8')
        for table in metadata.sorted_tables:
            self.assertIn('CREATE TABLE IF NOT EXISTS '+table.name,sql)
            self.assertIn('ALTER TABLE public.'+table.name+' ENABLE ROW LEVEL SECURITY',sql)
        self.assertNotIn('DROP TABLE',sql.upper())
        self.assertIn('BEGIN;',sql)
        self.assertIn('COMMIT;',sql)


if __name__=='__main__':
    unittest.main()
