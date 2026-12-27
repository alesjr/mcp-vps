import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mcp_vps import server


class RegistrationTests(unittest.TestCase):
    def test_registration_persists_and_preserves_configured_servers(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'config.toml'
            config.write_text('[servers.existing]\nhost="example.org"\nuser="root"\n')
            with patch.object(server, 'CONFIG_PATH', config):
                server.cadastrar_servidor('bancos', '192.0.2.10', 'root', 2222, '~/.ssh/id_ed25519')
                self.assertEqual(set(server._servers()), {'existing', 'bancos'})
                self.assertEqual(server._server('bancos')['port'], 2222)
                with self.assertRaises(ValueError):
                    server.cadastrar_servidor('existing', '192.0.2.11', 'root')
                self.assertEqual(server._server('existing')['host'], 'example.org')

    def test_rejects_invalid_connection_details(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'config.toml'
            config.write_text('')
            with patch.object(server, 'CONFIG_PATH', config):
                for alias, host, user, port in [('bad/name', 'example.org', 'root', 22), ('ok', 'host;command', 'root', 22), ('ok', 'example.org', '-bad', 22), ('ok', 'example.org', 'root', 0)]:
                    with self.subTest(alias=alias, host=host, user=user, port=port):
                        with self.assertRaises(ValueError):
                            server.cadastrar_servidor(alias, host, user, port)
