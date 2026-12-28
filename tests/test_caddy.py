import unittest
from unittest.mock import patch
from mcp_vps import server

class CaddyTests(unittest.TestCase):
    @patch('mcp_vps.server._invoke')
    def test_registration_passes_server_and_parameters(self, invoke):
        invoke.return_value = {'ok': True}
        server.caddy('vps2', 'adicionar', 'app.example.com', '192.0.2.10:3000')
        self.assertEqual(invoke.call_args.args[0], 'vps2')
        self.assertEqual(invoke.call_args.args[1]['domain'], 'app.example.com')

    def test_rejects_invalid_input(self):
        for domain, upstream in [('bad {', 'localhost:80'), ('example.com', 'x:80 }')]:
            with self.assertRaises(ValueError):
                server.caddy('vps2', 'adicionar', domain, upstream)

class RemoteCaddyTests(unittest.TestCase):
    def test_remote_add_remove_and_validation_failure(self):
        import json, os, subprocess, sys, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'caddy'
            root.mkdir()
            (root / 'Caddyfile').write_text('original')
            docker = Path(tmp) / 'docker'
            docker.write_text('#!/bin/sh\ncase "$*" in *bad.example.com*) exit 1;; esac\nexit 0\n')
            docker.chmod(0o755)
            script = server.REMOTE.replace("pathlib.Path('/opt/mcp-vps-caddy')", 'pathlib.Path(' + repr(str(root)) + ')')
            def call(action, domain='', upstream=''):
                payload = {'op':'caddy', 'action':action, 'domain':domain, 'upstream':upstream}
                env = dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH'])
                proc = subprocess.run([sys.executable, '-c', script], input=json.dumps(payload), text=True, capture_output=True, env=env)
                return json.loads(proc.stdout)
            self.assertIn('app.example.com', call('adicionar', 'app.example.com', '127.0.0.1:3000')['domains'])
            self.assertIn('error', call('adicionar', 'app.example.com', '127.0.0.1:3001'))
            self.assertEqual(call('listar')['domains'], {'app.example.com':'127.0.0.1:3000'})
            self.assertEqual(call('remover', 'app.example.com')['domains'], {})
