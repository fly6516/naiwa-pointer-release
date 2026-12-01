"""Exercise the real build wrapper, including GitHub's UTF-8 summary output."""

import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHA = 'a' * 40


class BuildSummaryTests(unittest.TestCase):
    def test_build_completes_with_github_summary_under_utf8_bash(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source'
            app = source / 'build/NaiwaPointer.app'
            (app / 'Contents/MacOS').mkdir(parents=True)
            (app / 'Contents/Resources/Cursors').mkdir(parents=True)
            (app / 'Contents/MacOS/NaiwaPointer').write_bytes(b'\xcf\xfa\xed\xfe\x0c\x00\x00\x01fixture')
            (app / 'Contents/Resources/AppIcon.icns').write_bytes(b'icon')
            (app / 'Contents/Resources/Cursors/arrow.png').write_bytes(b'cursor')
            info = {'CFBundleIdentifier': 'com.naiwa.pointer', 'CFBundleExecutable': 'NaiwaPointer',
                    'CFBundlePackageType': 'APPL', 'LSMinimumSystemVersion': '14.0'}
            with open(app / 'Contents/Info.plist', 'wb') as stream:
                plistlib.dump(info, stream)
            (source / 'scripts').mkdir()
            (source / 'scripts/build_app.sh').write_text('#!/usr/bin/env bash\nexit 0\n')

            tools = root / 'bin'
            tools.mkdir()
            stubs = {
                'git': '#!/bin/sh\nif [ "$3" = rev-parse ]; then printf "%s\\n" "' + SHA + '"; fi\n',
                'uname': '#!/bin/sh\nprintf "arm64\\n"\n',
                'xcodebuild': '#!/bin/sh\nexit 0\n',
                'swiftc': '#!/bin/sh\nexit 0\n',
                'codesign': '#!/bin/sh\nexit 0\n',
            }
            for name, body in stubs.items():
                tool = tools / name
                tool.write_text(body)
                tool.chmod(0o755)
            summary = root / 'summary.md'
            outputs = root / 'outputs.txt'
            env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ['PATH'],
                       LC_ALL='en_US.UTF-8', SOURCE_DIR=str(source), SOURCE_SHA=SHA,
                       RELEASE_VERSION='1.2.3', BUILD_NUMBER='7', OUTPUT_DIR=str(root / 'out'),
                       GITHUB_STEP_SUMMARY=str(summary), GITHUB_OUTPUT=str(outputs))
            # /bin/bash is Apple's Bash 3.2 on macOS; this is the runner's failing path.
            result = subprocess.run(['/bin/bash', str(ROOT / 'scripts/build.sh')],
                                    env=env, text=True, encoding='utf-8', errors='replace', capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((root / 'out/unsigned.zip').is_file())
            self.assertIn('archive_sha256=', outputs.read_text())
            self.assertIn('版本： 1.2.3；build： 7；架构：arm64', summary.read_text())
            self.assertIn(SHA, summary.read_text())


if __name__ == '__main__':
    unittest.main()
