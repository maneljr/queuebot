"""Exercise Telethon's actual DC-migration loop without opening a connection."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from telethon import errors, functions, types
from diagnostics.queue_probe import client_for


class DiagnosticLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_can_follow_phone_migration_but_measurement_never_retries(self):
        for login in (True, False):
            with self.subTest(login=login), tempfile.TemporaryDirectory() as folder:
                session = Path(folder)/'dedicated.session'
                # Existing session is required in measurement mode.
                session.touch()
                with patch('diagnostics.queue_probe.session_path', return_value=session), \
                     patch('diagnostics.queue_probe.credentials', return_value=(1,'test-only-api-hash')):
                    client = client_for('dedicated', 'unused', login=login)
                self.assertEqual(client._request_retries, 2 if login else 0)
                self.assertEqual(client.flood_sleep_threshold, 0)
                client.is_user_authorized = AsyncMock(return_value=False)
                client._switch_dc = AsyncMock()
                request = functions.auth.SendCodeRequest('000000000',1,'test-only-api-hash',types.CodeSettings())
                response = types.auth.SentCode(types.auth.SentCodeTypeApp(length=5),'test-only-code-hash')

                class Sender:
                    calls = 0

                    def send(self, request, ordered=False):
                        self.calls += 1
                        future = asyncio.get_running_loop().create_future()
                        if self.calls == 1:
                            future.set_exception(errors.PhoneMigrateError(request, capture=2))
                        else:
                            future.set_result(response)
                        return future

                sender = Sender()
                try:
                    if login:
                        self.assertIs(await client._call(sender, request), response)
                        self.assertEqual(sender.calls, 2)
                    else:
                        with self.assertRaises(errors.PhoneMigrateError):
                            await client._call(sender, request)
                        self.assertEqual(sender.calls, 1)
                    client._switch_dc.assert_awaited_once_with(2)
                finally:
                    client.session.close()
