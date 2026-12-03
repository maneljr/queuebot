import unittest

from scripts.check_secrets import private_path, scan_content


class PublicationTests(unittest.TestCase):
    def test_force_added_private_files_are_rejected(self):
        for path in ('runtime.env', 'deploy/deploy.env', '.env', '.env.cloud', 'data/metrics.csv', 'private/access.json',
                     'sessions/account.session', 'backup/session.sqlite3', 'service-account-prod.json',
                     '.vercel/project.json', 'doc/SUPABASE.md', 'doc/versions/old/README.md'):
            with self.subTest(path=path):
                self.assertTrue(private_path(path))

    def test_source_templates_tests_and_migrations_stay_public(self):
        for path in ('.env.example', '.env.cloud.example', 'cloud/api.py', 'tests/test_cloud.py',
                     'requirements.txt', 'doc/SECRETS.md', 'doc/DEPLOY.md',
                     'supabase/migrations/20261129105856_queuebot_initial_schema.sql'):
            with self.subTest(path=path):
                self.assertFalse(private_path(path))

    def test_known_secret_detected_without_echoing_value(self):
        value = b'unit-' + b'X' * 32
        findings = scan_content(b'config=' + value, {'TEST_SECRET':value})
        self.assertTrue(findings)
        self.assertNotIn(value.decode(), str(findings))

    def test_common_token_and_private_key_patterns_are_detected(self):
        examples = [b'ghp_' + b'A' * 40, b'sb_secret_' + b'a' * 32,
                    b'-----BEGIN ' + b'PRIVATE KEY-----']
        for content in examples:
            self.assertTrue(scan_content(content, {}))

    def test_database_password_is_detected_but_placeholder_is_allowed(self):
        prefix = b'postgresql://user:'
        self.assertTrue(scan_content(prefix + b'actual-password-value@host/database', {}))
        self.assertFalse(scan_content(prefix + b'SENHA_CODIFICADA@HOST/database', {}))

    def test_literal_sensitive_assignment_is_detected(self):
        content = b'TELEGRAM_API_HASH=' + b'"' + b'f' * 32 + b'"'
        self.assertTrue(scan_content(content, {}))


if __name__ == '__main__':
    unittest.main()
