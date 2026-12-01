#!/usr/bin/env python3
"""Pull public signed releases; only the destination's built-in token is needed."""

# MIT License
# Copyright (c) 2026 fly6516
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import URLError
from urllib.request import Request, urlopen
import uuid

PUBLISHER = 'fly6516/naiwa-pointer-release'
DESTINATION = 'cfngc4594/naiwa-pointer'
VERSION = r'(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})'
MAX_DMG = 512 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def version_tuple(tag):
    require(isinstance(tag, str) and re.fullmatch('v' + VERSION, tag), 'Invalid release tag')
    return tuple(int(part) for part in tag[1:].split('.'))


def public_json(path):
    # No Authorization header: public metadata and files never receive GH_TOKEN.
    request = Request('https://api.github.com/' + path, headers={
        'Accept': 'application/vnd.github+json', 'User-Agent': 'naiwa-release-sync'})
    with urlopen(request, timeout=30) as response:
        body = response.read(8 * 1024 * 1024 + 1)
    require(len(body) <= 8 * 1024 * 1024, 'Release metadata is too large')
    return json.loads(body)


def source_releases(version):
    if version:
        require(re.fullmatch(VERSION, version), 'Version must look like 1.0.0, without a v prefix')
        releases = [public_json('repos/' + PUBLISHER + '/releases/tags/v' + version)]
    else:
        releases = []
        for page in range(1, 21):
            batch = public_json('repos/' + PUBLISHER + '/releases?per_page=100&page=' + str(page))
            require(isinstance(batch, list), 'Invalid public release response')
            releases.extend(batch)
            if len(batch) < 100:
                break
        else:
            raise ValueError('Too many releases; select a version manually')
    stable = [release for release in releases if not release.get('draft') and not release.get('prerelease')
              and re.fullmatch('v' + VERSION, release.get('tag_name', ''))]
    if version:
        require(len(stable) == 1, 'Requested version is not a public stable release')
    tags = [release['tag_name'] for release in stable]
    require(len(tags) == len(set(tags)), 'Duplicate public release tags')
    return sorted(stable, key=lambda release: version_tuple(release['tag_name']))


def gh(*args):
    result = subprocess.run(['gh', *args], text=True, capture_output=True)
    require(result.returncode == 0, 'GitHub operation failed: ' + result.stderr.strip())
    return result.stdout


def destination_releases():
    pages = json.loads(gh('api', 'repos/' + DESTINATION + '/releases?per_page=100', '--paginate', '--slurp'))
    return {release['tag_name']: release for page in pages for release in page}


def asset_map(release, names):
    assets = release.get('assets', [])
    matches = {}
    for name in names:
        found = [asset for asset in assets if asset.get('name') == name]
        require(len(found) == 1, 'Missing or duplicate release asset: ' + name)
        matches[name] = found[0]
    return matches


def download(asset, tag, directory, limit):
    name = asset['name']
    require(name in ('release.json', 'SHA256SUMS.txt', 'NaiwaPointer-{}-arm64.dmg'.format(tag[1:])),
            'Unexpected asset filename')
    expected_url = 'https://github.com/' + PUBLISHER + '/releases/download/' + tag + '/' + name
    require(asset.get('browser_download_url') == expected_url, 'Asset is not from the trusted publisher')
    size = asset.get('size')
    require(type(size) is int and 0 < size <= limit, 'Invalid asset size')
    path = directory / name
    digest = hashlib.sha256()
    downloaded = 0
    request = Request(expected_url, headers={'User-Agent': 'naiwa-release-sync'})
    with urlopen(request, timeout=60) as response, open(path, 'xb') as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            downloaded += len(chunk)
            require(downloaded <= size and downloaded <= limit, 'Asset exceeds its declared size')
            digest.update(chunk)
            output.write(chunk)
    require(downloaded == size, 'Truncated release asset')
    if asset.get('digest'):
        require(asset['digest'] == 'sha256:' + digest.hexdigest(), 'GitHub asset digest mismatch')
    return path, digest.hexdigest()


def validate_manifest(manifest, tag):
    require(isinstance(manifest, dict), 'Invalid release manifest')
    expected = {
        'source_repository': DESTINATION, 'version': tag[1:], 'architecture': 'arm64',
        'minimum_macos': '14.0', 'dmg_filename': 'NaiwaPointer-{}-arm64.dmg'.format(tag[1:]),
    }
    require(all(manifest.get(key) == value for key, value in expected.items()), 'Release metadata mismatch')
    for key, pattern in (
        ('source_sha', r'[a-f0-9]{40}'), ('release_workflow_sha', r'[a-f0-9]{40}'),
        ('dmg_sha256', r'[a-f0-9]{64}'), ('team_id', r'[A-Z0-9]{10}'),
        ('signing_certificate_sha1', r'[A-Fa-f0-9]{40}'), ('build_number', r'[1-9][0-9]{0,17}'),
        ('workflow_run', re.escape(PUBLISHER) + r'/actions/runs/[1-9][0-9]*'),
    ):
        require(isinstance(manifest.get(key), str) and re.fullmatch(pattern, manifest[key]),
                'Invalid manifest field: ' + key)
    for key in ('app_notarization_id', 'dmg_notarization_id'):
        value = manifest.get(key)
        require(isinstance(value, str) and str(uuid.UUID(value)) == value.lower(), 'Invalid notarization ID')


def validate_source(source_dir, sha, tag):
    ancestor = subprocess.run(['git', '-C', str(source_dir), 'merge-base', '--is-ancestor', sha, 'origin/main'],
                              capture_output=True, text=True)
    require(ancestor.returncode == 0, 'Signed source SHA does not belong to this repository main history')
    existing_tag = subprocess.run(['git', '-C', str(source_dir), 'rev-parse', '--verify', 'refs/tags/' + tag + '^{commit}'],
                                  capture_output=True, text=True)
    if existing_tag.returncode == 0:
        require(existing_tag.stdout.strip() == sha, 'Existing version tag points to different source code')


def sync_one(release, existing, source_dir, directory, highest):
    tag = release['tag_name']
    version_tuple(tag)
    name = 'NaiwaPointer-{}-arm64.dmg'.format(tag[1:])
    names = (name, 'SHA256SUMS.txt', 'release.json')
    assets = asset_map(release, names)
    manifest_path, _ = download(assets['release.json'], tag, directory, 64 * 1024)
    manifest = json.loads(manifest_path.read_text())
    validate_manifest(manifest, tag)
    validate_source(source_dir, manifest['source_sha'], tag)

    if tag in existing:
        local = existing[tag]
        require(not local.get('draft'), 'An existing draft blocks ' + tag + '; inspect and remove the failed draft before retrying')
        local_assets = asset_map(local, names)
        digest = local_assets[name].get('digest')
        if digest:
            require(digest == 'sha256:' + manifest['dmg_sha256'], 'Existing published DMG differs; refusing to replace it')
        print('Already published; leaving unchanged:', tag)
        return False

    dmg_path, digest = download(assets[name], tag, directory, MAX_DMG)
    sums_path, _ = download(assets['SHA256SUMS.txt'], tag, directory, 4096)
    require(digest == manifest['dmg_sha256'], 'DMG SHA-256 mismatch')
    require(sums_path.read_text() == '{}  {}\n'.format(digest, name), 'SHA256SUMS.txt mismatch')

    notes = directory / 'notes.md'
    notes.write_text(
        'Naiwa Pointer {} — Apple Silicon / macOS 14+\n\n'
        '源码提交：[{}](https://github.com/{}/commit/{})\n\n'
        '应用及 DMG 已由签名仓库完成 Developer ID 签名、公证和票据附加；'
        '本次同步验证了文件摘要和源码归属，未重新构建。\n\n'
        '签名产物来源：https://github.com/{}/releases/tag/{}\n\n'
        '下载 DMG，将 NaiwaPointer.app 拖入 Applications。\n'.format(
            tag[1:], manifest['source_sha'], DESTINATION, manifest['source_sha'], PUBLISHER, tag))
    # Existing matching source tags can be reused; neither tags nor assets are overwritten.
    gh('release', 'create', tag, '--repo', DESTINATION, '--target', manifest['source_sha'],
       '--title', 'Naiwa Pointer ' + tag[1:], '--notes-file', str(notes), '--draft')
    gh('release', 'upload', tag, '--repo', DESTINATION, str(dmg_path), str(sums_path), str(manifest_path))
    latest = highest is None or version_tuple(tag) >= highest
    gh('release', 'edit', tag, '--repo', DESTINATION, '--draft=false', '--latest=' + str(latest).lower())
    print('Published:', 'https://github.com/' + DESTINATION + '/releases/tag/' + tag)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-dir', type=Path, required=True)
    parser.add_argument('--version', default='')
    args = parser.parse_args()
    try:
        require(os.environ.get('GITHUB_REPOSITORY') == DESTINATION, 'Run only in the upstream source repository')
        require(os.environ.get('GH_TOKEN'), 'The workflow must provide its built-in GITHUB_TOKEN')
        releases = source_releases(args.version)
        if not releases:
            print('No public stable signed releases yet; nothing to sync.')
            return
        existing = destination_releases()
        versions = [version_tuple(tag) for tag, release in existing.items()
                    if re.fullmatch('v' + VERSION, tag) and not release.get('draft') and not release.get('prerelease')]
        highest = max(versions) if versions else None
        published = 0
        with tempfile.TemporaryDirectory(prefix='naiwa-sync-', dir=os.environ.get('RUNNER_TEMP')) as temp:
            for release in releases:
                with tempfile.TemporaryDirectory(prefix=release['tag_name'] + '-', dir=temp) as version_temp:
                    if sync_one(release, existing, args.source_dir, Path(version_temp), highest):
                        published += 1
                        highest = max(highest or (0, 0, 0), version_tuple(release['tag_name']))
        message = '同步完成：新发布 {} 个版本，其余已发布版本保持不变。'.format(published)
        print(message)
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
                stream.write(message + '\n')
    except (ValueError, OSError, URLError, json.JSONDecodeError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
