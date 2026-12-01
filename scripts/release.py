#!/usr/bin/env python3
"""Validate release inputs and handle untrusted bundles without executing them."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import re
import stat
import zipfile

APP = "NaiwaPointer.app"
SOURCE = "cfngc4594/naiwa-pointer"
IDENTIFIER = "com.naiwa.pointer"
MAX_SIZE = 512 * 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_inputs(sha, version, build):
    require(re.fullmatch(r"[0-9a-f]{40}", sha), "Source SHA must be 40 lowercase hex characters")
    require(re.fullmatch(r"(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})", version),
            "Version must be three numeric components, e.g. 1.2.0 (no v prefix)")
    require(re.fullmatch(r"[1-9][0-9]{0,17}", build), "Build number must be a positive integer")


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def allowed_file(path):
    parts = path.parts
    if path == PurePosixPath(APP, "Contents", "Info.plist"):
        return True
    if path == PurePosixPath(APP, "Contents", "MacOS", "NaiwaPointer"):
        return True
    if parts[:3] == (APP, "Contents", "Resources"):
        return path == PurePosixPath(APP, "Contents", "Resources", "AppIcon.icns") or (
            len(parts) == 5 and parts[3] == "Cursors" and path.suffix == ".png")
    return False


def validate_tree(app, version, build):
    require(app.is_dir() and not app.is_symlink(), "Missing regular app directory")
    total = 0
    for root, directories, files in os.walk(app, followlinks=False):
        for name in directories + files:
            path = Path(root, name)
            require(not path.is_symlink(), "Bundle symlinks are not supported")
            if path.is_dir():
                continue
            require(path.is_file(), "Bundle contains a special file")
            relative = PurePosixPath(*path.relative_to(app.parent).parts)
            require(allowed_file(relative), "Unexpected bundle file: " + str(relative))
            total += path.stat().st_size
    require(total <= MAX_SIZE, "Bundle exceeds 512 MiB")
    with open(app / "Contents/Info.plist", "rb") as stream:
        info = plistlib.load(stream)
    expected = {
        "CFBundleIdentifier": IDENTIFIER,
        "CFBundleExecutable": "NaiwaPointer",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": build,
        "LSMinimumSystemVersion": "14.0",
    }
    require(all(info.get(key) == value for key, value in expected.items()), "Unexpected bundle metadata")
    binary = app / "Contents/MacOS/NaiwaPointer"
    with open(binary, "rb") as stream:
        header = stream.read(8)
    require(header == b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01", "Expected a thin arm64 Mach-O executable")
    require((app / "Contents/Resources/AppIcon.icns").is_file(), "App icon is missing")
    require(any((app / "Contents/Resources/Cursors").glob("*.png")), "Cursor resources are missing")


def prepare(source, output, sha, version, build):
    validate_inputs(sha, version, build)
    app = source / "build" / APP
    require(not app.is_symlink(), "App must not be a symlink")
    plist = app / "Contents/Info.plist"
    require(not plist.is_symlink(), "Info.plist must not be a symlink")
    with open(plist, "rb") as stream:
        info = plistlib.load(stream)
    info.update(CFBundleShortVersionString=version, CFBundleVersion=build)
    with open(plist, "wb") as stream:
        plistlib.dump(info, stream)
    # The caller removes the upstream ad-hoc signature before this check.
    validate_tree(app, version, build)
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "unsigned.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as package:
        for path in sorted(app.rglob("*")):
            if path.is_file():
                package.write(path, str(path.relative_to(app.parent)))
    metadata = {
        "source_repository": SOURCE, "source_sha": sha, "version": version,
        "build_number": build, "architecture": "arm64", "minimum_macos": "14.0",
        "unsigned_sha256": sha256(archive),
    }
    (output / "build.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(metadata["unsigned_sha256"])


def unpack(archive, output, expected_digest, version, build):
    require(re.fullmatch(r"[0-9a-f]{64}", expected_digest), "Missing expected archive SHA-256")
    require(sha256(archive) == expected_digest, "Unsigned archive SHA-256 mismatch")
    require(not output.exists(), "Extraction directory already exists")
    with zipfile.ZipFile(archive) as package:
        members = package.infolist()
        require(0 < len(members) <= 4096, "Invalid ZIP entry count")
        require(sum(item.file_size for item in members) <= MAX_SIZE, "ZIP expands beyond 512 MiB")
        names = set()
        for item in members:
            path = PurePosixPath(item.filename)
            require(not item.is_dir() and allowed_file(path), "Unexpected ZIP entry")
            require(str(path) == item.filename and ".." not in path.parts and "\\" not in item.filename,
                    "Unsafe ZIP path")
            require(item.filename not in names, "Duplicate ZIP entry")
            names.add(item.filename)
            mode = item.external_attr >> 16
            require(stat.S_IFMT(mode) in (0, stat.S_IFREG), "ZIP special files and symlinks are forbidden")
        output.mkdir(parents=True)
        for item in members:
            target = output.joinpath(*PurePosixPath(item.filename).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(item) as src, open(target, "xb") as dest:
                # Read at most the declared size + 1, even for malformed archives.
                remaining = item.file_size
                while remaining:
                    chunk = src.read(min(1024 * 1024, remaining))
                    require(chunk, "Truncated ZIP entry")
                    dest.write(chunk)
                    remaining -= len(chunk)
                require(not src.read(1), "Unexpected ZIP entry length")
            target.chmod(0o755 if target.name == "NaiwaPointer" else 0o644)
    validate_tree(output / APP, version, build)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "prepare", "unpack"))
    parser.add_argument("--sha", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--build", required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--digest")
    args = parser.parse_args()
    try:
        validate_inputs(args.sha, args.version, args.build)
        if args.command == "prepare":
            require(args.source is not None and args.output is not None, "Missing source/output")
            prepare(args.source, args.output, args.sha, args.version, args.build)
        elif args.command == "unpack":
            require(args.archive is not None and args.output is not None, "Missing archive/output")
            unpack(args.archive, args.output, args.digest or "", args.version, args.build)
    except (ValueError, OSError, zipfile.BadZipFile, plistlib.InvalidFileException) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
