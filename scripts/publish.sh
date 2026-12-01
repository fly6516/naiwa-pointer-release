#!/usr/bin/env bash
set -euo pipefail

: "${OUTPUT_DIR:?Set OUTPUT_DIR}"
: "${SOURCE_SHA:?Set SOURCE_SHA}"
: "${RELEASE_VERSION:?Set RELEASE_VERSION}"
: "${BUILD_NUMBER:?Set BUILD_NUMBER}"
: "${GITHUB_REPOSITORY:?Set GITHUB_REPOSITORY}"
: "${RELEASE_REPOSITORY:?Set RELEASE_REPOSITORY}"
: "${GITHUB_SHA:?Set GITHUB_SHA}"
: "${GH_TOKEN:?Set GH_TOKEN}"

TOOLS_DIR="$(cd "$(dirname "$0")" && pwd)"
python3 "$TOOLS_DIR/release.py" validate \
  --sha "$SOURCE_SHA" --version "$RELEASE_VERSION" --build "$BUILD_NUMBER"
if [[ "$RELEASE_REPOSITORY" != "$GITHUB_REPOSITORY" ]]; then
  echo 'Publish only to the current repository; cross-repository writes are disabled.' >&2
  exit 1
fi
TARGET_SHA="$GITHUB_SHA"
python3 - "$OUTPUT_DIR" <<'PY'
import hashlib
import json
import os
from pathlib import Path
import sys
output = Path(sys.argv[1])
name = 'NaiwaPointer-{}-arm64.dmg'.format(os.environ['RELEASE_VERSION'])
expected_files = {name, 'release.json', 'SHA256SUMS.txt'}
if {p.name for p in output.iterdir()} != expected_files or any(p.is_symlink() or not p.is_file() for p in output.iterdir()):
    raise SystemExit('Unexpected release files')
with open(output / 'release.json') as stream:
    manifest = json.load(stream)
expected = {
    'source_repository': 'cfngc4594/naiwa-pointer', 'source_sha': os.environ['SOURCE_SHA'],
    'version': os.environ['RELEASE_VERSION'], 'build_number': os.environ['BUILD_NUMBER'],
    'architecture': 'arm64', 'dmg_filename': name, 'release_workflow_sha': os.environ['GITHUB_SHA'],
}
if not all(manifest.get(k) == v for k, v in expected.items()):
    raise SystemExit('Release metadata mismatch')
digest = hashlib.sha256((output / name).read_bytes()).hexdigest()
if manifest.get('dmg_sha256') != digest or (output / 'SHA256SUMS.txt').read_text() != '{}  {}\n'.format(digest, name):
    raise SystemExit('Release checksum mismatch')
PY

TAG="v$RELEASE_VERSION"
if gh release view "$TAG" --repo "$RELEASE_REPOSITORY" >/dev/null 2>&1; then
  echo "Release $TAG already exists; refusing to replace published assets." >&2
  exit 1
fi
NOTES="$(mktemp)"
trap 'rm -f "$NOTES"' EXIT
cat > "$NOTES" <<EOF
Naiwa Pointer $RELEASE_VERSION — Apple Silicon / macOS 14+

源码：[cfngc4594/naiwa-pointer@$SOURCE_SHA](https://github.com/cfngc4594/naiwa-pointer/commit/$SOURCE_SHA)

应用和 DMG 均已使用 Developer ID 签名、通过 Apple 公证并附加票据。
下载 DMG 后，将 NaiwaPointer.app 拖入 Applications。

本 Release 保存在签名产物仓库，供下载和检查；此工作流不会向源码仓库发布。

SHA256SUMS.txt 提供安装包校验值；release.json 记录源码、构建和公证信息。
本仓库的 MIT 许可证适用于发布工具；应用和素材的授权以原项目权利人的授权为准。
EOF

# Keep incomplete uploads in a draft; never overwrite an existing release.
gh release create "$TAG" --repo "$RELEASE_REPOSITORY" --target "$TARGET_SHA" \
  --title "Naiwa Pointer $RELEASE_VERSION" --notes-file "$NOTES" --draft
gh release upload "$TAG" --repo "$RELEASE_REPOSITORY" \
  "$OUTPUT_DIR/NaiwaPointer-${RELEASE_VERSION}-arm64.dmg" \
  "$OUTPUT_DIR/SHA256SUMS.txt" "$OUTPUT_DIR/release.json"
gh release edit "$TAG" --repo "$RELEASE_REPOSITORY" --draft=false --latest
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  echo "已发布：https://github.com/$RELEASE_REPOSITORY/releases/tag/$TAG" >> "$GITHUB_STEP_SUMMARY"
fi
