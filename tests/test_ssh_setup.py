import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch
from mcp_vps import server


class SSHSetupTests(unittest.TestCase):
    def test_installs_and_records_generated_key_after_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'config.toml'
            config.write_text('[servers.test]\nhost="example.org"\nuser="root"\n')
            (Path(temp) / '.env.vps').write_text('VPS_PASSWORD=secret\n')
            real_run = subprocess.run
            calls = []

            def run(args, **kwargs):
                calls.append(args)
                if args[0] == 'ssh-keygen':
                    return real_run(args, **kwargs)
                return subprocess.CompletedProcess(args, 0, '', '')

            with patch.object(server, 'CONFIG_PATH', config), patch.object(server, '_ssh_host_is_known', return_value=True), patch.object(server.subprocess, 'run', side_effect=run):
                result = server.preparar_chave_ssh('test', '.env.vps', 'VPS_PASSWORD')
                self.assertTrue(result['ok'])
                self.assertTrue(Path(result['chave_publica']).is_file())
                self.assertIn('test', config.with_name('config.toml.keys.json').read_text())
                self.assertTrue(any(args[0] == 'ssh-copy-id' for args in calls))
                self.assertNotIn('secret', repr(calls))

    def test_rejects_env_path_outside_config_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'config.toml'
            config.write_text('[servers.test]\nhost="example.org"\nuser="root"\n')
            with patch.object(server, 'CONFIG_PATH', config):
                with self.assertRaises(ValueError):
                    server.preparar_chave_ssh('test', '../passwords', 'VPS_PASSWORD')

    def test_refuses_existing_host_before_generating_key(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'config.toml'
            config.write_text('[servers.test]\nhost="example.org"\nuser="root"\n')
            env = Path(temp) / '.env.vps'
            env.write_text('VPS_PASSWORD=secret\n')
            with patch.object(server, 'CONFIG_PATH', config), patch.object(server, '_ssh_host_is_known', return_value=False):
                result = server.preparar_chave_ssh('test', '.env.vps', 'VPS_PASSWORD')
                self.assertFalse(result['ok'])
                self.assertFalse((Path(temp) / '.mcp-vps-keys').exists())
