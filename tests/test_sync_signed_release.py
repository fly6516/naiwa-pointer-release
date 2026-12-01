import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sync_signed_release', ROOT / 'upstream/scripts/sync_signed_release.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.name = 'NaiwaPointer-1.2.3-arm64.dmg'
        self.dmg = b'signed-public-dmg-fixture'
        digest = hashlib.sha256(self.dmg).hexdigest()
        self.manifest = {
            'source_repository': sync.DESTINATION, 'source_sha': 'a' * 40, 'version': '1.2.3',
            'build_number': '7', 'architecture': 'arm64', 'minimum_macos': '14.0',
            'team_id': 'ABCDEFGHIJ', 'signing_certificate_sha1': 'B' * 40,
            'app_notarization_id': '11111111-2222-3333-4444-555555555555',
            'dmg_notarization_id': 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee',
            'dmg_filename': self.name, 'dmg_sha256': digest, 'release_workflow_sha': 'b' * 40,
            'workflow_run': sync.PUBLISHER + '/actions/runs/123',
        }
        self.files = {
            self.name: self.dmg,
            'release.json': json.dumps(self.manifest).encode(),
            'SHA256SUMS.txt': '{}  {}\n'.format(digest, self.name).encode(),
        }
        self.release = {'tag_name': 'v1.2.3', 'draft': False, 'prerelease': False}
        self.update_assets()
        self.calls = []
        self.requests = []

    def update_assets(self):
        self.release['assets'] = [
            {'name': name, 'size': len(body), 'digest': 'sha256:' + hashlib.sha256(body).hexdigest(),
             'browser_download_url': 'https://github.com/' + sync.PUBLISHER + '/releases/download/v1.2.3/' + name}
            for name, body in self.files.items()]

    def open_asset(self, request, **kwargs):
        self.requests.append(request)
        self.assertIsNone(request.get_header('Authorization'))
        name = request.full_url.rsplit('/', 1)[1]
        return io.BytesIO(self.files[name])

    def gh(self, *args):
        self.calls.append(args)
        return ''

    def run_sync(self, existing=None, highest=None):
        with patch.object(sync, 'urlopen', side_effect=self.open_asset), \
                patch.object(sync, 'gh', side_effect=self.gh), patch.object(sync, 'validate_source') as source, \
                contextlib.redirect_stdout(io.StringIO()):
            result = sync.sync_one(self.release, existing or {}, self.root, self.root, highest)
        source.assert_called_once_with(self.root, 'a' * 40, 'v1.2.3')
        return result

    def test_mirrors_original_bytes_to_source_commit(self):
        with patch.dict(os.environ, GH_TOKEN='destination-token-only'):
            self.assertTrue(self.run_sync())
        self.assertEqual([args[1] for args in self.calls], ['create', 'upload', 'edit'])
        self.assertIn('a' * 40, self.calls[0])
        self.assertIn(sync.DESTINATION, self.calls[0])
        self.assertEqual((self.root / self.name).read_bytes(), self.dmg)
        self.assertEqual((self.root / 'release.json').read_bytes(), self.files['release.json'])
        self.assertIn('--latest=true', self.calls[-1])
        self.assertFalse(any('--clobber' in args for args in self.calls))

    def test_backfill_does_not_replace_newer_latest(self):
        self.assertTrue(self.run_sync(highest=(2, 0, 0)))
        self.assertIn('--latest=false', self.calls[-1])

    def test_repeat_sync_does_not_create_or_upload(self):
        self.assertFalse(self.run_sync(existing={'v1.2.3': copy.deepcopy(self.release)}))
        self.assertEqual(self.calls, [])
        self.assertEqual(len(self.requests), 1, 'Existing release should only need the small source manifest')

    def test_existing_draft_is_not_overwritten(self):
        draft = dict(self.release, draft=True)
        with self.assertRaisesRegex(ValueError, 'existing draft'):
            self.run_sync(existing={'v1.2.3': draft})
        self.assertEqual(self.calls, [])

    def test_existing_different_dmg_is_not_overwritten(self):
        existing = copy.deepcopy(self.release)
        next(asset for asset in existing['assets'] if asset['name'] == self.name)['digest'] = 'sha256:' + '0' * 64
        with self.assertRaisesRegex(ValueError, 'Existing published DMG differs'):
            self.run_sync(existing={'v1.2.3': existing})
        self.assertEqual(self.calls, [])

    def test_invalid_manifest_source_and_workflow_are_rejected(self):
        for key, value in [('source_repository', 'attacker/repo'), ('source_sha', 'main'),
                           ('version', '9.9.9'), ('architecture', 'x86_64'),
                           ('workflow_run', 'attacker/repo/actions/runs/123')]:
            manifest = dict(self.manifest, **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError):
                sync.validate_manifest(manifest, 'v1.2.3')

    def test_foreign_download_url_never_receives_request(self):
        asset = copy.deepcopy(self.release['assets'][0])
        asset['browser_download_url'] = 'https://example.invalid/file'
        with patch.object(sync, 'urlopen') as network, self.assertRaisesRegex(ValueError, 'trusted publisher'):
            sync.download(asset, 'v1.2.3', self.root, sync.MAX_DMG)
        network.assert_not_called()

    def test_oversized_asset_is_rejected_before_download(self):
        asset = dict(self.release['assets'][0], size=sync.MAX_DMG + 1)
        with patch.object(sync, 'urlopen') as network, self.assertRaisesRegex(ValueError, 'asset size'):
            sync.download(asset, 'v1.2.3', self.root, sync.MAX_DMG)
        network.assert_not_called()

    def test_corrupted_dmg_prevents_every_release_write(self):
        self.files[self.name] = b'corrupted-but-completely-downloaded'
        self.update_assets()
        with self.assertRaisesRegex(ValueError, 'DMG SHA-256 mismatch'):
            self.run_sync()
        self.assertEqual(self.calls, [])

    def test_bad_checksum_file_prevents_every_release_write(self):
        self.files['SHA256SUMS.txt'] = b'wrong checksum\n'
        self.update_assets()
        with self.assertRaisesRegex(ValueError, 'SHA256SUMS.txt mismatch'):
            self.run_sync()
        self.assertEqual(self.calls, [])

    def test_missing_asset_prevents_every_release_write(self):
        self.release['assets'].pop()
        with self.assertRaisesRegex(ValueError, 'Missing or duplicate'):
            self.run_sync()
        self.assertEqual(self.calls, [])

    def test_failed_upload_keeps_draft_and_does_not_publish(self):
        def fail_upload(*args):
            self.calls.append(args)
            if args[:2] == ('release', 'upload'):
                raise ValueError('upload failed')
            return ''
        with patch.object(sync, 'urlopen', side_effect=self.open_asset), \
                patch.object(sync, 'gh', side_effect=fail_upload), patch.object(sync, 'validate_source'):
            with self.assertRaisesRegex(ValueError, 'upload failed'):
                sync.sync_one(self.release, {}, self.root, self.root, None)
        self.assertEqual([args[1] for args in self.calls], ['create', 'upload'])

    def test_polling_catches_up_stable_versions_in_order(self):
        versions = [dict(self.release, tag_name='v2.0.0'), dict(self.release, tag_name='v1.0.0'),
                    dict(self.release, tag_name='v3.0.0', draft=True),
                    dict(self.release, tag_name='v4.0.0', prerelease=True)]
        with patch.object(sync, 'public_json', return_value=versions):
            releases = sync.source_releases('')
        self.assertEqual([release['tag_name'] for release in releases], ['v1.0.0', 'v2.0.0'])

    def test_public_metadata_requests_do_not_include_token(self):
        with patch.dict(os.environ, GH_TOKEN='secret-destination-token'), \
                patch.object(sync, 'urlopen', return_value=io.BytesIO(b'[]')) as network:
            self.assertEqual(sync.public_json('repos/' + sync.PUBLISHER + '/releases'), [])
        self.assertIsNone(network.call_args.args[0].get_header('Authorization'))

    def test_source_sha_and_existing_tag_are_checked_against_git(self):
        repo = self.root / 'repo'
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(['git', '-C', str(repo), *args], text=True, stderr=subprocess.PIPE).strip()
        git('init', '-q', '-b', 'main')
        (repo / 'file').write_text('first')
        git('add', 'file')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'first')
        first = git('rev-parse', 'HEAD')
        git('tag', 'v1.2.3')
        git('update-ref', 'refs/remotes/origin/main', first)
        sync.validate_source(repo, first, 'v1.2.3')
        (repo / 'file').write_text('second')
        git('add', 'file')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'second')
        second = git('rev-parse', 'HEAD')
        with self.assertRaisesRegex(ValueError, 'main history'):
            sync.validate_source(repo, second, 'v1.2.3')
        git('update-ref', 'refs/remotes/origin/main', second)
        with self.assertRaisesRegex(ValueError, 'different source'):
            sync.validate_source(repo, second, 'v1.2.3')


if __name__ == '__main__':
    unittest.main()
