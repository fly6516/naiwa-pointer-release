#!/usr/bin/env bash
set -euo pipefail
umask 077

: "${APP_PATH:?Set APP_PATH}"
: "${OUTPUT_DIR:?Set OUTPUT_DIR}"
: "${RUNNER_TEMP:?Set RUNNER_TEMP}"
: "${SOURCE_SHA:?Set SOURCE_SHA}"
: "${RELEASE_VERSION:?Set RELEASE_VERSION}"
: "${BUILD_NUMBER:?Set BUILD_NUMBER}"
: "${APPLE_CERTIFICATE_P12_BASE64:?Configure the signing environment secrets}"
: "${APPLE_CERTIFICATE_PASSWORD:?Configure APPLE_CERTIFICATE_PASSWORD}"
: "${APPLE_API_PRIVATE_KEY:?Configure APPLE_API_PRIVATE_KEY}"
: "${APPLE_API_KEY_ID:?Configure APPLE_API_KEY_ID}"
: "${APPLE_API_ISSUER_ID:?Configure APPLE_API_ISSUER_ID}"
: "${APPLE_TEAM_ID:?Configure APPLE_TEAM_ID}"
: "${APPLE_SIGNING_IDENTITY:?Configure the certificate SHA-1 fingerprint}"

TOOLS_DIR="$(cd "$(dirname "$0")" && pwd)"
python3 "$TOOLS_DIR/release.py" validate \
  --sha "$SOURCE_SHA" --version "$RELEASE_VERSION" --build "$BUILD_NUMBER"
[[ "$APPLE_TEAM_ID" =~ ^[A-Z0-9]{10}$ ]]
[[ "$APPLE_SIGNING_IDENTITY" =~ ^[A-Fa-f0-9]{40}$ ]]
[[ "$APPLE_API_KEY_ID" =~ ^[A-Z0-9]{10}$ ]]
[[ "$APPLE_API_ISSUER_ID" =~ ^[a-fA-F0-9-]{36}$ ]]
test -d "$APP_PATH"
test ! -L "$APP_PATH"

SIGN_TEMP="$(mktemp -d "$RUNNER_TEMP/naiwa-signing.XXXXXX")"
KEYCHAIN="$SIGN_TEMP/signing.keychain-db"
KEY_PATH="$SIGN_TEMP/AuthKey.p8"
CERT_PATH="$SIGN_TEMP/certificate.p12"
KEYCHAIN_PASSWORD="$(openssl rand -hex 32)"
echo "::add-mask::$KEYCHAIN_PASSWORD"
MOUNT_POINT=""
cleanup() {
  local result=$?
  trap - EXIT
  if [[ -n "$MOUNT_POINT" ]]; then
    hdiutil detach "$MOUNT_POINT" -quiet || true
  fi
  if [[ -f "$SIGN_TEMP/search-list.json" ]]; then
    python3 "$TOOLS_DIR/keychain.py" restore --state "$SIGN_TEMP/search-list.json" >/dev/null 2>&1 || true
  fi
  security delete-keychain "$KEYCHAIN" >/dev/null 2>&1 || true
  rm -rf "$SIGN_TEMP"
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Read secret bytes from the environment, never interpolate them into script text.
python3 - "$CERT_PATH" "$KEY_PATH" <<'PY'
import base64
import os
from pathlib import Path
import sys
Path(sys.argv[1]).write_bytes(base64.b64decode(os.environ['APPLE_CERTIFICATE_P12_BASE64'], validate=True))
key = os.environ['APPLE_API_PRIVATE_KEY']
if not key.startswith('-----BEGIN PRIVATE KEY-----'):
    raise SystemExit('APPLE_API_PRIVATE_KEY must contain the original multiline .p8 file')
Path(sys.argv[2]).write_text(key)
PY
unset APPLE_CERTIFICATE_P12_BASE64 APPLE_API_PRIVATE_KEY

echo '==> Creating temporary signing keychain'
security create-keychain -p "$KEYCHAIN_PASSWORD" "$KEYCHAIN"
security set-keychain-settings -lut 3600 "$KEYCHAIN"
security unlock-keychain -p "$KEYCHAIN_PASSWORD" "$KEYCHAIN"
echo '==> Registering temporary keychain search path'
python3 "$TOOLS_DIR/keychain.py" register --keychain "$KEYCHAIN" --state "$SIGN_TEMP/search-list.json"
echo '==> Importing Apple Developer ID G2 intermediate certificate'
security import "$TOOLS_DIR/../certificates/developer-id-g2.pem" -k "$KEYCHAIN" >/dev/null
echo '==> Importing signing certificate and private key'
security import "$CERT_PATH" -P "$APPLE_CERTIFICATE_PASSWORD" \
  -k "$KEYCHAIN" -T /usr/bin/codesign >/dev/null
unset APPLE_CERTIFICATE_PASSWORD
rm -f "$CERT_PATH"
echo '==> Validating imported signing identity'
python3 "$TOOLS_DIR/keychain.py" check --keychain "$KEYCHAIN" --identity "$APPLE_SIGNING_IDENTITY"
echo '==> Configuring private key access for codesign'
security set-key-partition-list -S apple-tool:,apple:,codesign: -s \
  -k "$KEYCHAIN_PASSWORD" "$KEYCHAIN" >/dev/null

# A single executable app: do not recursively sign unexpected bundled code.
echo '==> Signing application'
codesign --force --timestamp --options runtime --keychain "$KEYCHAIN" \
  --sign "$APPLE_SIGNING_IDENTITY" "$APP_PATH"
codesign --verify --strict --verbose=2 "$APP_PATH"
SIGNATURE="$(codesign --display --verbose=4 "$APP_PATH" 2>&1)"
echo "$SIGNATURE" | grep -Fx "TeamIdentifier=$APPLE_TEAM_ID"
echo "$SIGNATURE" | grep -F 'Authority=Developer ID Application:'
echo "$SIGNATURE" | grep -E 'flags=.*runtime'

notarize() {
  local artifact="$1" receipt="$2"
  local result=0
  xcrun notarytool submit "$artifact" \
    --key "$KEY_PATH" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER_ID" \
    --wait --timeout 20m --output-format json > "$receipt" || result=$?
  python3 - "$receipt" "$result" <<'PY'
import json
import sys
with open(sys.argv[1]) as stream:
    receipt = json.load(stream)
print('Notarization:', receipt.get('id'), receipt.get('status'))
if sys.argv[2] != '0' or receipt.get('status') != 'Accepted':
    raise SystemExit('Notarization failed or timed out; inspect the submission in Apple Developer services before retrying')
PY
}

ditto -c -k --keepParent "$APP_PATH" "$SIGN_TEMP/app.zip"
notarize "$SIGN_TEMP/app.zip" "$SIGN_TEMP/app-notary.json"
xcrun stapler staple "$APP_PATH"
xcrun stapler validate "$APP_PATH"
spctl --assess --type execute --verbose=2 "$APP_PATH"

STAGING="$SIGN_TEMP/dmg-root"
mkdir "$STAGING"
ditto "$APP_PATH" "$STAGING/NaiwaPointer.app"
ln -s /Applications "$STAGING/Applications"
mkdir -p "$OUTPUT_DIR"
DMG="$OUTPUT_DIR/NaiwaPointer-${RELEASE_VERSION}-arm64.dmg"
hdiutil create -volname 'Naiwa Pointer' -srcfolder "$STAGING" \
  -format UDZO -fs HFS+ -ov "$DMG"
codesign --force --timestamp --keychain "$KEYCHAIN" --sign "$APPLE_SIGNING_IDENTITY" "$DMG"
codesign --verify --strict --verbose=2 "$DMG"
notarize "$DMG" "$SIGN_TEMP/dmg-notary.json"
xcrun stapler staple "$DMG"
xcrun stapler validate "$DMG"
spctl --assess --type open --context context:primary-signature --verbose=2 "$DMG"

# Validate the actual app inside the final image as well as the staging bundle.
MOUNT_POINT="$SIGN_TEMP/mounted"
mkdir "$MOUNT_POINT"
hdiutil attach "$DMG" -readonly -nobrowse -mountpoint "$MOUNT_POINT" -quiet
codesign --verify --strict --verbose=2 "$MOUNT_POINT/NaiwaPointer.app"
xcrun stapler validate "$MOUNT_POINT/NaiwaPointer.app"
spctl --assess --type execute --verbose=2 "$MOUNT_POINT/NaiwaPointer.app"
hdiutil detach "$MOUNT_POINT" -quiet
MOUNT_POINT=""

python3 - "$DMG" "$SIGN_TEMP/app-notary.json" "$SIGN_TEMP/dmg-notary.json" <<'PY'
import hashlib
import json
import os
from pathlib import Path
import sys
dmg = Path(sys.argv[1])
digest = hashlib.sha256(dmg.read_bytes()).hexdigest()
with open(sys.argv[2]) as stream:
    app_receipt = json.load(stream)
with open(sys.argv[3]) as stream:
    dmg_receipt = json.load(stream)
manifest = {
    'source_repository': 'cfngc4594/naiwa-pointer',
    'source_sha': os.environ['SOURCE_SHA'],
    'version': os.environ['RELEASE_VERSION'],
    'build_number': os.environ['BUILD_NUMBER'],
    'architecture': 'arm64', 'minimum_macos': '14.0',
    'team_id': os.environ['APPLE_TEAM_ID'],
    'signing_certificate_sha1': os.environ['APPLE_SIGNING_IDENTITY'].upper(),
    'app_notarization_id': app_receipt['id'],
    'dmg_notarization_id': dmg_receipt['id'],
    'dmg_filename': dmg.name, 'dmg_sha256': digest,
    'release_workflow_sha': os.environ.get('GITHUB_SHA', ''),
    'workflow_run': '{}/actions/runs/{}'.format(os.environ.get('GITHUB_REPOSITORY', ''), os.environ.get('GITHUB_RUN_ID', '')),
}
(dmg.parent / 'release.json').write_text(json.dumps(manifest, indent=2) + '\n')
(dmg.parent / 'SHA256SUMS.txt').write_text('{}  {}\n'.format(digest, dmg.name))
PY
chmod 644 "$OUTPUT_DIR"/*
