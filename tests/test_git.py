import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mcp_vps.server import REMOTE


class GitPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.origin = self.root / 'origin.git'
        self.seed = self.root / 'seed'
        self.target = self.root / 'deployment'
        self.run_git('init', '--bare', '--initial-branch=main', str(self.origin))
        self.run_git('init', '--initial-branch=main', str(self.seed))
        self.run_git('-C', str(self.seed), 'config', 'user.name', 'Tester')
        self.run_git('-C', str(self.seed), 'config', 'user.email', 'tester@example.com')
        (self.seed / 'app.txt').write_text('one')
        self.run_git('-C', str(self.seed), 'add', 'app.txt')
        self.run_git('-C', str(self.seed), 'commit', '-m', 'initial')
        self.run_git('-C', str(self.seed), 'remote', 'add', 'origin', str(self.origin))
        self.run_git('-C', str(self.seed), 'push', '-u', 'origin', 'main')

    def run_git(self, *args):
        return subprocess.run(['git', *args], check=True, capture_output=True, text=True)

    def operation(self, action, branch='main'):
        payload = {'op': 'git', 'action': action, 'path': str(self.target),
                   'url': str(self.origin), 'branch': branch}
        result = subprocess.run([sys.executable, '-c', REMOTE], input=json.dumps(payload),
                                capture_output=True, text=True)
        return json.loads(result.stdout)

    def test_clone_update_and_protect_local_changes(self):
        self.assertEqual(self.operation('clone')['exit_code'], 0)
        (self.seed / 'app.txt').write_text('two')
        self.run_git('-C', str(self.seed), 'commit', '-am', 'update')
        self.run_git('-C', str(self.seed), 'push')
        self.assertEqual(self.operation('publicar')['exit_code'], 0)
        self.assertEqual((self.target / 'app.txt').read_text(), 'two')
        (self.target / 'local.txt').write_text('preserve')
        self.assertIn('error', self.operation('publicar'))
        self.assertEqual((self.target / 'local.txt').read_text(), 'preserve')

    def test_reject_invalid_branch_and_existing_target(self):
        self.target.mkdir()
        (self.target / 'important').write_text('keep')
        self.assertIn('error', self.operation('clone'))
        self.assertIn('error', self.operation('publicar', '--help'))
        self.assertTrue((self.target / 'important').exists())

    def test_publish_branch_and_reject_divergent_history(self):
        self.assertEqual(self.operation('clone')['exit_code'], 0)
        self.run_git('-C', str(self.seed), 'switch', '-c', 'feature/demo')
        (self.seed / 'app.txt').write_text('feature')
        self.run_git('-C', str(self.seed), 'commit', '-am', 'feature')
        self.run_git('-C', str(self.seed), 'push', '-u', 'origin', 'feature/demo')
        self.assertEqual(self.operation('publicar', 'feature/demo')['exit_code'], 0)
        self.assertEqual((self.target / 'app.txt').read_text(), 'feature')
        self.run_git('-C', str(self.target), 'config', 'user.name', 'Tester')
        self.run_git('-C', str(self.target), 'config', 'user.email', 'tester@example.com')
        (self.target / 'app.txt').write_text('local commit')
        self.run_git('-C', str(self.target), 'commit', '-am', 'local')
        self.assertIn('error', self.operation('publicar', 'feature/demo'))
        self.assertEqual((self.target / 'app.txt').read_text(), 'local commit')


if __name__ == '__main__':
    unittest.main()
