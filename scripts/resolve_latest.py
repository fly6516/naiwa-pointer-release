#!/usr/bin/env python3
"""Resolve the checked-out upstream main without executing any upstream code."""

import argparse
import os
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from release import validate_inputs


def resolve_source(source_dir):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(source_dir), *args], text=True).strip()

    sha = git('rev-parse', 'HEAD')
    if sha != git('rev-parse', 'refs/remotes/origin/main'):
        raise ValueError('Source checkout must point to origin/main')
    # Read the committed blob, not a possibly modified working-tree file.
    # This is metadata parsing only; never source/execute the upstream shell script.
    script = git('show', sha + ':scripts/build_app.sh')
    versions = re.findall(
        r'<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>', script)
    if len(versions) != 1:
        raise ValueError('Cannot uniquely read the upstream app version; use the manual workflow')
    version = versions[0]
    validate_inputs(sha, version, '1')
    return sha, version


def github_exists(path):
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'naiwa-pointer-release'}
    token = os.environ.get('GH_TOKEN')
    if token:
        headers['Authorization'] = 'Bearer ' + token
    request = Request('https://api.github.com/' + path, headers=headers)
    try:
        with urlopen(request, timeout=30):
            return True
    except HTTPError as error:
        if error.code == 404:
            return False
        raise ValueError('GitHub version lookup failed (HTTP {}); refusing to continue'.format(error.code)) from error


def ensure_unpublished(repository, version):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('Invalid release repository')
    validate_inputs('0' * 40, version, '1')
    tag = 'v' + version
    for endpoint in ('releases/tags/', 'git/ref/tags/'):
        if github_exists('repos/' + repository + '/' + endpoint + tag):
            raise ValueError(
                '{} already exists as a Release or tag. Update the upstream version, '
                'or use the manual workflow with a new version; existing assets will not be replaced.'.format(tag))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', type=Path, required=True)
    parser.add_argument('--release-repository', required=True)
    args = parser.parse_args()
    try:
        sha, version = resolve_source(args.source_dir)
        print('Upstream main SHA:', sha)
        print('Upstream app version:', version)
        ensure_unpublished(args.release_repository, version)
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
                stream.write('source_sha={}\nversion={}\n'.format(sha, version))
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
                stream.write(
                    '## 简化发布参数\n\n'
                    '- 上游分支：`main`\n'
                    '- 源码：https://github.com/cfngc4594/naiwa-pointer/commit/{}\n'
                    '- 自动读取的版本：`{}`\n'
                    '- 同版本 Release 和标签检查：不存在\n'
                    '- 构建后仍需批准 `macos-signing`，才会开始签名和公证。\n'.format(sha, version))
    except (ValueError, OSError, subprocess.CalledProcessError, URLError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
