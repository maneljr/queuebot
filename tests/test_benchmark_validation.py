import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from diagnostics.benchmark import BenchmarkValidationError, DEFAULTS, execute
from tests import test_benchmark as helpers


class ValidationMessageTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_validation_message_preserved_in_private_manifest(self):
        fake = helpers.CampaignTests().fake_adapter()
        message = 'Use um supergrupo privado exclusivo para testes.'
        async def preflight(self):
            raise BenchmarkValidationError(message)
        fake.preflight = preflight
        with tempfile.TemporaryDirectory() as folder, patch('diagnostics.benchmark.TelegramAdapter', fake):
            code, result = await execute(DEFAULTS, 'unused', folder, preflight_only=True)
            manifest = json.loads((result/'manifest.json').read_text())
        self.assertEqual(code, 1)
        self.assertEqual(manifest['validation_error'], message)
        self.assertEqual(manifest['restoration'], 'not_changed')
