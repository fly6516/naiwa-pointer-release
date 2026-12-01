import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import plistlib
import stat
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('release', ROOT / 'scripts/release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)
SHA = 'a' * 40


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def app(self):
        app = self.root / 'source/build/NaiwaPointer.app'
        (app / 'Contents/MacOS').mkdir(parents=True)
        (app / 'Contents/Resources/Cursors').mkdir(parents=True)
        (app / 'Contents/MacOS/NaiwaPointer').write_bytes(b'\xcf\xfa\xed\xfe\x0c\x00\x00\x01fixture')
        (app / 'Contents/Resources/AppIcon.icns').write_bytes(b'icon')
        (app / 'Contents/Resources/Cursors/arrow.png').write_bytes(b'cursor')
        info = {'CFBundleIdentifier': 'com.naiwa.pointer', 'CFBundleExecutable': 'NaiwaPointer',
                'CFBundlePackageType': 'APPL', 'LSMinimumSystemVersion': '14.0'}
        with open(app / 'Contents/Info.plist', 'wb') as stream:
            plistlib.dump(info, stream)
        return app

    def archive(self, entries):
        path = self.root / 'malicious.zip'
        with zipfile.ZipFile(path, 'w') as package:
            for name, content in entries:
                package.writestr(name, content)
        return path

    def reject_archive(self, path, digest=None):
        with self.assertRaises(ValueError):
            release.unpack(path, self.root / 'unpacked', digest or release.sha256(path), '1.2.0', '7')
        self.assertFalse((self.root / 'unpacked').exists())

    def test_valid_inputs(self):
        release.validate_inputs(SHA, '1.2.0', '7')

    def test_invalid_inputs_cannot_be_shell_expressions_or_refs(self):
        for sha, version, build in [
            ('main', '1.0.0', '1'), (SHA + '\n', '1.0.0', '1'),
            (SHA, '$(id)', '1'), (SHA, '1.2.3; id', '1'),
            (SHA, 'v1.2.3', '1'), (SHA, '01.2.3', '1'),
            (SHA, '1.2.3-beta', '1'), (SHA, '1.2.3', '0'),
        ]:
            with self.subTest(sha=sha, version=version, build=build), self.assertRaises(ValueError):
                release.validate_inputs(sha, version, build)

    def test_prepare_unpack_roundtrip_preserves_executable_and_metadata(self):
        self.app()
        with contextlib.redirect_stdout(io.StringIO()):
            release.prepare(self.root / 'source', self.root / 'out', SHA, '1.2.0', '7')
        archive = self.root / 'out/unsigned.zip'
        release.unpack(archive, self.root / 'unpacked', release.sha256(archive), '1.2.0', '7')
        app = self.root / 'unpacked/NaiwaPointer.app'
        self.assertTrue(os.access(app / 'Contents/MacOS/NaiwaPointer', os.X_OK))
        with open(app / 'Contents/Info.plist', 'rb') as stream:
            info = plistlib.load(stream)
        self.assertEqual(info['CFBundleVersion'], '7')
        self.assertEqual(info['CFBundleShortVersionString'], '1.2.0')
        metadata = json.loads((self.root / 'out/build.json').read_text())
        self.assertEqual(metadata['source_sha'], SHA)

    def test_bundle_rejects_extra_executable_and_symlink(self):
        app = self.app()
        extra = app / 'Contents/MacOS/helper'
        extra.write_text('malicious helper')
        with self.assertRaises(ValueError):
            release.prepare(self.root / 'source', self.root / 'out', SHA, '1.2.0', '7')
        extra.unlink()
        extra.symlink_to('/etc/passwd')
        with self.assertRaises(ValueError):
            release.prepare(self.root / 'source', self.root / 'out', SHA, '1.2.0', '7')

    def test_archive_rejects_path_traversal_absolute_and_normalized_paths(self):
        for name in ['../outside', '/tmp/owned', 'NaiwaPointer.app/Contents/Resources/Cursors/../owned.png',
                     'NaiwaPointer.app//Contents/Info.plist', 'NaiwaPointer.app/Contents/Resources/Cursors/a\\b.png']:
            with self.subTest(name=name):
                self.reject_archive(self.archive([(name, b'bad')]))

    def test_archive_rejects_symlinks(self):
        item = zipfile.ZipInfo('NaiwaPointer.app/Contents/Info.plist')
        item.create_system = 3
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.reject_archive(self.archive([(item, b'/etc/passwd')]))

    def test_archive_rejects_duplicate_entries(self):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            path = self.archive([('NaiwaPointer.app/Contents/Info.plist', b'a')] * 2)
        self.reject_archive(path)

    def test_archive_rejects_wrong_digest(self):
        self.reject_archive(self.archive([('NaiwaPointer.app/Contents/Info.plist', b'a')]), '0' * 64)

    def test_archive_rejects_expansion_limit_before_extraction(self):
        path = self.archive([('NaiwaPointer.app/Contents/Info.plist', b'oversized')])
        with patch.object(release, 'MAX_SIZE', 1):
            self.reject_archive(path)

    def publication(self):
        output = self.root / 'signed'
        output.mkdir()
        name = 'NaiwaPointer-1.2.0-arm64.dmg'
        (output / name).write_bytes(b'signed-dmg-fixture')
        digest = hashlib.sha256((output / name).read_bytes()).hexdigest()
        manifest = {
            'source_repository': release.SOURCE, 'source_sha': SHA,
            'version': '1.2.0', 'build_number': '7', 'architecture': 'arm64',
            'dmg_filename': name, 'dmg_sha256': digest, 'release_workflow_sha': 'b' * 40,
        }
        (output / 'release.json').write_text(json.dumps(manifest))
        (output / 'SHA256SUMS.txt').write_text(f'{digest}  {name}\n')
        tools = self.root / 'bin'
        tools.mkdir()
        gh = tools / 'gh'
        gh.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALL_LOG"\nif [ "$1 $2" = "release view" ]; then exit 1; fi\n')
        gh.chmod(0o755)
        env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ['PATH'],
                   OUTPUT_DIR=str(output), SOURCE_SHA=SHA, RELEASE_VERSION='1.2.0', BUILD_NUMBER='7',
                   GITHUB_REPOSITORY='example/release', GITHUB_SHA='b' * 40, GH_TOKEN='test-token',
                   RELEASE_REPOSITORY='example/release',
                   CALL_LOG=str(self.root / 'gh-calls'))
        return output, env

    def run_publisher(self, env):
        return subprocess.run(['bash', str(ROOT / 'scripts/publish.sh')], env=env, capture_output=True, text=True)

    def test_publish_uses_draft_upload_then_publish(self):
        _, env = self.publication()
        result = self.run_publisher(env)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (self.root / 'gh-calls').read_text().splitlines()
        self.assertEqual([line.split()[1] for line in calls], ['view', 'create', 'upload', 'edit'])
        self.assertIn('--draft', calls[1])
        self.assertIn('--draft=false', calls[3])
        self.assertNotIn('--clobber', '\n'.join(calls))
        self.assertIn('--repo example/release', calls[1])
        self.assertIn('--target ' + 'b' * 40, calls[1])

    def test_local_publication_uses_workflow_commit_and_original_assets(self):
        output, env = self.publication()
        env['RELEASE_REPOSITORY'] = env['GITHUB_REPOSITORY']
        before = (output / 'NaiwaPointer-1.2.0-arm64.dmg').read_bytes()
        result = self.run_publisher(env)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (self.root / 'gh-calls').read_text().splitlines()
        self.assertIn('--repo example/release', calls[1])
        self.assertIn('--target ' + 'b' * 40, calls[1])
        self.assertEqual((output / 'NaiwaPointer-1.2.0-arm64.dmg').read_bytes(), before)

    def test_publish_refuses_direct_cross_repository_write(self):
        _, env = self.publication()
        env['RELEASE_REPOSITORY'] = 'cfngc4594/naiwa-pointer'
        self.assertNotEqual(self.run_publisher(env).returncode, 0)
        self.assertFalse((self.root / 'gh-calls').exists())

    def test_publish_rejects_unexpected_destination(self):
        _, env = self.publication()
        env['RELEASE_REPOSITORY'] = 'another/repository'
        self.assertNotEqual(self.run_publisher(env).returncode, 0)
        self.assertFalse((self.root / 'gh-calls').exists())

    def test_publish_rejects_tampered_dmg_before_any_api_call(self):
        output, env = self.publication()
        (output / 'NaiwaPointer-1.2.0-arm64.dmg').write_bytes(b'tampered')
        self.assertNotEqual(self.run_publisher(env).returncode, 0)
        self.assertFalse((self.root / 'gh-calls').exists())

    def test_publish_rejects_wrong_source_before_any_api_call(self):
        output, env = self.publication()
        path = output / 'release.json'
        metadata = json.loads(path.read_text())
        metadata['source_sha'] = 'c' * 40
        path.write_text(json.dumps(metadata))
        self.assertNotEqual(self.run_publisher(env).returncode, 0)
        self.assertFalse((self.root / 'gh-calls').exists())

    def test_publish_refuses_existing_release(self):
        _, env = self.publication()
        gh = self.root / 'bin/gh'
        gh.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALL_LOG"\nexit 0\n')
        self.assertNotEqual(self.run_publisher(env).returncode, 0)
        self.assertEqual(len((self.root / 'gh-calls').read_text().splitlines()), 1)

    def test_publish_does_not_publish_after_failed_upload(self):
        _, env = self.publication()
        gh = self.root / 'bin/gh'
        gh.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$CALL_LOG"\ncase "$2" in view|upload) exit 1;; esac\n')
        self.assertNotEqual(self.run_publisher(env).returncode, 0)
        self.assertNotIn('release edit', (self.root / 'gh-calls').read_text())


if __name__ == '__main__':
    unittest.main()
