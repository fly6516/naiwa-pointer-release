#!/usr/bin/env bash
set -euo pipefail

TOOLS_DIR="$(cd "$(dirname "$0")" && pwd)"
: "${SOURCE_DIR:?Set SOURCE_DIR}"
: "${SOURCE_SHA:?Set SOURCE_SHA}"
: "${RELEASE_VERSION:?Set RELEASE_VERSION}"
: "${BUILD_NUMBER:?Set BUILD_NUMBER}"
: "${OUTPUT_DIR:?Set OUTPUT_DIR}"

python3 "$TOOLS_DIR/release.py" validate \
  --sha "$SOURCE_SHA" --version "$RELEASE_VERSION" --build "$BUILD_NUMBER"
git -C "$SOURCE_DIR" merge-base --is-ancestor "$SOURCE_SHA" origin/main
git -C "$SOURCE_DIR" checkout --detach "$SOURCE_SHA"
test "$(git -C "$SOURCE_DIR" rev-parse HEAD)" = "$SOURCE_SHA"
test "$(uname -m)" = arm64
xcodebuild -version
swiftc --version
python3 --version

# Upstream code runs only in this credential-free build job.
bash "$SOURCE_DIR/scripts/build_app.sh"
APP="$SOURCE_DIR/build/NaiwaPointer.app"
codesign --remove-signature "$APP"
rm -rf "$APP/Contents/_CodeSignature"
python3 "$TOOLS_DIR/release.py" prepare \
  --sha "$SOURCE_SHA" --version "$RELEASE_VERSION" --build "$BUILD_NUMBER" \
  --source "$SOURCE_DIR" --output "$OUTPUT_DIR"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  DIGEST="$(shasum -a 256 "$OUTPUT_DIR/unsigned.zip" | awk '{print $1}')"
  echo "archive_sha256=$DIGEST" >> "$GITHUB_OUTPUT"
fi
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo '## 待批准的构建'
    echo "- 源码： https://github.com/cfngc4594/naiwa-pointer/commit/$SOURCE_SHA"
    echo "- 版本： ${RELEASE_VERSION}；build： ${BUILD_NUMBER}；架构：arm64"
    echo "- 未签名压缩包 SHA-256： $(shasum -a 256 "$OUTPUT_DIR/unsigned.zip" | awk '{print $1}')"
    echo '- 正式发布前，请核对该提交与本次构建结果，再批准 macos-signing 环境。'
  } >> "$GITHUB_STEP_SUMMARY"
fi
