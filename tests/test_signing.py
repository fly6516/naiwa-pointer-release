"""Exercise signing failure boundaries with fake Apple tools, never real credentials."""

import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]

MOCK = r'''#!/usr/bin/env python3
import json
import os
from pathlib import Path
import shutil
import sys
tool = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ['CALL_LOG'], 'a') as log:
    # Deliberately do not record credential arguments.
    log.write(tool + ' ' + (args[0] if args else '') + '\n')
if tool == 'security':
    if args[0] == 'create-keychain':
        Path(args[-1]).touch()
    elif args[0] == 'delete-keychain':
        Path(args[-1]).unlink(missing_ok=True)
elif tool == 'codesign':
    if '--display' in args:
        print('TeamIdentifier=' + os.environ.get('MOCK_TEAM', 'ABCDEFGHIJ'))
        print('Authority=Developer ID Application: Test (ABCDEFGHIJ)')
        print('CodeDirectory v=20500 flags=0x10000(runtime)')
elif tool == 'xcrun':
    if args[:2] == ['notarytool', 'submit']:
        artifact = args[2]
        invalid = os.environ.get('MOCK_NOTARY_FAILURE', '')
        status = 'Invalid' if invalid == 'app' or (invalid == 'dmg' and artifact.endswith('.dmg')) else 'Accepted'
        print(json.dumps({'id': 'test-submission', 'status': status}))
elif tool == 'ditto':
    src, dest = Path(args[-2]), Path(args[-1])
    if '-c' in args:
        dest.write_bytes(b'fake-zip')
    else:
        shutil.copytree(src, dest)
elif tool == 'hdiutil':
    if args[0] == 'create':
        Path(args[-1]).write_bytes(b'fake-signed-dmg')
        source = args[args.index('-srcfolder') + 1]
        Path(os.environ['STAGING_RECORD']).write_text(source)
    elif args[0] == 'attach':
        mount = Path(args[args.index('-mountpoint') + 1])
        staging = Path(Path(os.environ['STAGING_RECORD']).read_text())
        shutil.copytree(staging / 'NaiwaPointer.app', mount / 'NaiwaPointer.app')
'''


class SigningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        tools = self.root / 'bin'
        tools.mkdir()
        for tool in ('security', 'codesign', 'xcrun', 'ditto', 'hdiutil', 'spctl'):
            path = tools / tool
            path.write_text(textwrap.dedent(MOCK))
            path.chmod(0o755)
        app = self.root / 'NaiwaPointer.app'
        app.mkdir()
        runner = self.root / 'runner'
        runner.mkdir()
        self.env = dict(
            os.environ, PATH=str(tools) + os.pathsep + os.environ['PATH'],
            RUNNER_TEMP=str(runner), APP_PATH=str(app), OUTPUT_DIR=str(self.root / 'out'),
            SOURCE_SHA='a' * 40, RELEASE_VERSION='1.0.0', BUILD_NUMBER='1',
            APPLE_CERTIFICATE_P12_BASE64=base64.b64encode(b'fake-private-key').decode(),
            APPLE_CERTIFICATE_PASSWORD='test-password-never-log',
            APPLE_API_PRIVATE_KEY='-----BEGIN PRIVATE KEY-----\nfake\n-----END PRIVATE KEY-----\n',
            APPLE_TEAM_ID='ABCDEFGHIJ', APPLE_SIGNING_IDENTITY='a' * 40,
            APPLE_API_KEY_ID='1234567890', APPLE_API_ISSUER_ID='11111111-2222-3333-4444-555555555555',
            CALL_LOG=str(self.root / 'calls'), STAGING_RECORD=str(self.root / 'staging'),
        )

    def run_signer(self):
        result = subprocess.run(['bash', str(ROOT / 'scripts/sign.sh')], env=self.env, capture_output=True, text=True)
        self.assertEqual(list((self.root / 'runner').iterdir()), [], 'Temporary credentials survived cleanup')
        self.assertNotIn(self.env['APPLE_CERTIFICATE_PASSWORD'], result.stdout + result.stderr)
        self.assertNotIn(self.env['APPLE_API_PRIVATE_KEY'], result.stdout + result.stderr)
        return result

    def test_success_notarizes_app_and_dmg_and_cleans_keys(self):
        result = self.run_signer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = (self.root / 'calls').read_text()
        self.assertEqual(calls.count('xcrun notarytool'), 2)
        self.assertIn('hdiutil attach', calls)
        self.assertIn('hdiutil detach', calls)
        output = self.root / 'out'
        self.assertEqual({p.name for p in output.iterdir()},
                         {'NaiwaPointer-1.0.0-arm64.dmg', 'release.json', 'SHA256SUMS.txt'})
        self.assertEqual(json.loads((output / 'release.json').read_text())['team_id'], 'ABCDEFGHIJ')

    def test_wrong_team_stops_before_notarization(self):
        self.env['MOCK_TEAM'] = 'WRONGTEAM1'
        self.assertNotEqual(self.run_signer().returncode, 0)
        self.assertNotIn('xcrun notarytool', (self.root / 'calls').read_text())
        self.assertFalse((self.root / 'out').exists())

    def test_rejected_app_never_creates_dmg(self):
        self.env['MOCK_NOTARY_FAILURE'] = 'app'
        self.assertNotEqual(self.run_signer().returncode, 0)
        self.assertNotIn('hdiutil create', (self.root / 'calls').read_text())
        self.assertFalse((self.root / 'out').exists())

    def test_rejected_dmg_never_writes_release_manifest(self):
        self.env['MOCK_NOTARY_FAILURE'] = 'dmg'
        self.assertNotEqual(self.run_signer().returncode, 0)
        self.assertFalse((self.root / 'out/release.json').exists())
        self.assertNotIn('hdiutil attach', (self.root / 'calls').read_text())


if __name__ == '__main__':
    unittest.main()
