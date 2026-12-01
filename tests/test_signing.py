"""Exercise signing failure boundaries with fake Apple tools, never real credentials."""

import base64
import json
import os
from pathlib import Path
import hashlib
import ssl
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
    elif args[0] == 'list-keychains':
        if '-s' in args:
            Path(os.environ['KEYCHAIN_REGISTRATION']).write_text(json.dumps(args[args.index('-s') + 1:]))
        else:
            print('"/tmp/fixture login.keychain-db"')
    elif args[0] == 'find-certificate':
        if os.environ.get('MOCK_IDENTITY_MODE') != 'missing-certificate':
            print('SHA-1 hash: ' + 'A' * 40)
    elif args[0] == 'find-identity':
        mode = os.environ.get('MOCK_IDENTITY_MODE', 'valid')
        if mode not in ('missing-certificate', 'missing-key') and ('-v' not in args or mode != 'untrusted'):
            print('1) ' + 'A' * 40 + ' "Developer ID Application: Test (ABCDEFGHIJ)"')
    elif args[0] == 'set-key-partition-list' and os.environ.get('MOCK_FAIL_KEY_ACCESS'):
        print('error: The specified item could not be found in the keychain.', file=sys.stderr)
        raise SystemExit(1)
elif tool == 'codesign':
    if '--sign' in args and os.environ.get('MOCK_REQUIRE_SEARCH_LIST'):
        state = Path(os.environ['KEYCHAIN_REGISTRATION'])
        registered = json.loads(state.read_text()) if state.exists() else []
        if args[args.index('--keychain') + 1] not in registered:
            print('error: The specified item could not be found in the keychain.', file=sys.stderr)
            raise SystemExit(1)
    if '--display' in args:
        print('TeamIdentifier=' + os.environ.get('MOCK_TEAM', 'ABCDEFGHIJ'))
        print('Authority=Developer ID Application: Test (ABCDEFGHIJ)')
        print('CodeDirectory v=20500 flags=0x10000(runtime)')
elif tool == 'xcrun':
    if args[:2] == ['notarytool', 'submit']:
        if os.environ.get('MOCK_NOTARY_EMPTY'):
            print('Apple request failed', file=sys.stderr)
            raise SystemExit(1)
        artifact = args[2]
        invalid = os.environ.get('MOCK_NOTARY_FAILURE', '')
        status = 'Invalid' if invalid == 'app' or (invalid == 'dmg' and artifact.endswith('.dmg')) else 'Accepted'
        Path(os.environ['NOTARY_STATE']).write_text(status)
        if os.environ.get('MOCK_NOTARY_TIMEOUT') and '--wait' in args:
            print(json.dumps({'id': 'test-submission', 'message': 'Timeout of 1200 second(s) was reached before processing completed.'}), file=sys.stderr)
            raise SystemExit(124)
        print(json.dumps({'id': 'test-submission', 'status': status}))
    elif args[:2] == ['notarytool', 'info']:
        status = 'In Progress' if os.environ.get('MOCK_NOTARY_TIMEOUT') else Path(os.environ['NOTARY_STATE']).read_text()
        progress = Path(os.environ['NOTARY_STATE'] + '.polled')
        if os.environ.get('MOCK_NOTARY_PENDING_ONCE') and not progress.exists():
            status = 'In Progress'
            progress.touch()
        print(json.dumps({'id': 'test-submission', 'status': status}))
    elif args[:2] == ['notarytool', 'log']:
        print(json.dumps({'status': 'Invalid', 'issues': [{'message': 'Fixture rejection'}]}))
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
            KEYCHAIN_REGISTRATION=str(self.root / 'keychain-registration'),
            NOTARY_STATE=str(self.root / 'notary-state'),
        )

    def run_signer(self):
        result = subprocess.run(['bash', str(ROOT / 'scripts/sign.sh')], env=self.env, capture_output=True, text=True)
        remaining = list((self.root / 'runner').iterdir())
        self.assertTrue(all(path.name == 'notarization' for path in remaining),
                        'Temporary credentials survived cleanup')
        for directory in remaining:
            for receipt in directory.iterdir():
                self.assertEqual(receipt.suffix, '.json')
                self.assertNotIn(self.env['APPLE_API_PRIVATE_KEY'], receipt.read_text())
        self.assertNotIn(self.env['APPLE_CERTIFICATE_PASSWORD'], result.stdout + result.stderr)
        self.assertNotIn(self.env['APPLE_API_PRIVATE_KEY'], result.stdout + result.stderr)
        registration = self.root / 'keychain-registration'
        if registration.exists():
            self.assertEqual(json.loads(registration.read_text()), ['/tmp/fixture login.keychain-db'])
        return result

    def test_success_notarizes_app_and_dmg_and_cleans_keys(self):
        result = self.run_signer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = (self.root / 'calls').read_text()
        self.assertGreaterEqual(calls.count('xcrun notarytool'), 2)
        self.assertIn('hdiutil attach', calls)
        self.assertIn('hdiutil detach', calls)
        output = self.root / 'out'
        self.assertEqual({p.name for p in output.iterdir()},
                         {'NaiwaPointer-1.0.0-arm64.dmg', 'release.json', 'SHA256SUMS.txt'})
        self.assertEqual(json.loads((output / 'release.json').read_text())['team_id'], 'ABCDEFGHIJ')

    def test_signing_registers_keychain_and_restores_search_list(self):
        self.env['MOCK_REQUIRE_SEARCH_LIST'] = '1'
        result = self.run_signer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads((self.root / 'keychain-registration').read_text()),
                         ['/tmp/fixture login.keychain-db'])

    def test_wrong_p12_certificate_is_reported_before_signing(self):
        self.env['MOCK_IDENTITY_MODE'] = 'missing-certificate'
        result = self.run_signer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('P12 does not contain APPLE_SIGNING_IDENTITY', result.stderr)
        self.assertNotIn('codesign', (self.root / 'calls').read_text())

    def test_p12_without_private_key_is_reported_before_signing(self):
        self.env['MOCK_IDENTITY_MODE'] = 'missing-key'
        result = self.run_signer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('no matching private key', result.stderr)
        self.assertNotIn('codesign', (self.root / 'calls').read_text())

    def test_untrusted_identity_is_reported_separately(self):
        self.env['MOCK_IDENTITY_MODE'] = 'untrusted'
        result = self.run_signer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('signing identity is not valid', result.stderr)
        self.assertNotIn('codesign', (self.root / 'calls').read_text())

    def test_key_access_error_reports_stage_without_secret(self):
        self.env['MOCK_FAIL_KEY_ACCESS'] = '1'
        result = self.run_signer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Configuring private key access for codesign', result.stdout)
        self.assertNotIn('==> Signing application', result.stdout)

    def test_bundled_intermediate_matches_apple_public_certificate(self):
        pem = (ROOT / 'certificates/developer-id-g2.pem').read_text()
        der = ssl.PEM_cert_to_DER_cert(pem)
        self.assertEqual(hashlib.sha256(der).hexdigest(),
                         'f16cd3c54c7f83cea4bf1a3e6a0819c8aaa8e4a1528fd144715f350643d2df3a')

    def test_wrong_team_stops_before_notarization(self):
        self.env['MOCK_TEAM'] = 'WRONGTEAM1'
        self.assertNotEqual(self.run_signer().returncode, 0)
        self.assertNotIn('xcrun notarytool', (self.root / 'calls').read_text())
        self.assertFalse((self.root / 'out').exists())

    def test_rejected_app_never_creates_dmg(self):
        self.env['MOCK_NOTARY_FAILURE'] = 'app'
        self.assertNotEqual(self.run_signer().returncode, 0)
        self.assertNotIn('hdiutil create', (self.root / 'calls').read_text())
        receipt = json.loads((self.root / 'runner/notarization/app-notary.json').read_text())
        self.assertEqual(receipt['status'], 'Invalid')
        self.assertEqual(receipt['id'], 'test-submission')
        diagnostic = json.loads((self.root / 'runner/notarization/app-notary-log.json').read_text())
        self.assertEqual(diagnostic['issues'][0]['message'], 'Fixture rejection')
        self.assertFalse((self.root / 'out').exists())

    def test_notary_timeout_preserves_submission_id_without_json_traceback(self):
        self.env.update(MOCK_NOTARY_TIMEOUT='1', NOTARY_TIMEOUT_SECONDS='0.05', NOTARY_POLL_SECONDS='0.01')
        result = self.run_signer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('test-submission', result.stdout + result.stderr)
        self.assertIn('In Progress', result.stdout + result.stderr)
        self.assertNotIn('JSONDecodeError', result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stdout + result.stderr)
        self.assertNotIn('hdiutil create', (self.root / 'calls').read_text())
        receipt = json.loads((self.root / 'runner/notarization/app-notary.json').read_text())
        self.assertEqual(receipt['status'], 'In Progress')
        self.assertEqual(receipt['id'], 'test-submission')

    def test_notary_polling_continues_to_acceptance(self):
        self.env.update(MOCK_NOTARY_PENDING_ONCE='1', NOTARY_POLL_SECONDS='0.01')
        result = self.run_signer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('In Progress', result.stdout)
        self.assertIn('Accepted', result.stdout)
        receipt = json.loads((self.root / 'runner/notarization/dmg-notary.json').read_text())
        self.assertEqual(receipt['status'], 'Accepted')

    def test_notary_empty_output_reports_error_without_traceback(self):
        self.env['MOCK_NOTARY_EMPTY'] = '1'
        result = self.run_signer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('returned no valid JSON', result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        self.assertNotIn('hdiutil create', (self.root / 'calls').read_text())

    def test_rejected_dmg_never_writes_release_manifest(self):
        self.env['MOCK_NOTARY_FAILURE'] = 'dmg'
        self.assertNotEqual(self.run_signer().returncode, 0)
        self.assertFalse((self.root / 'out/release.json').exists())
        self.assertNotIn('hdiutil attach', (self.root / 'calls').read_text())


if __name__ == '__main__':
    unittest.main()
