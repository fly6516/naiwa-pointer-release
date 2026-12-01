#!/usr/bin/env python3
"""Register temporary signing keychains and validate identities without logging keys."""

import argparse
import json
from pathlib import Path
import re
import shlex
import subprocess


def security(*args):
    result = subprocess.run(['security', *args], capture_output=True, text=True, errors='replace')
    if result.returncode:
        raise ValueError('Keychain operation failed: ' + args[0])
    return result.stdout


def register(keychain, state):
    original = shlex.split(security('list-keychains', '-d', 'user'))
    state.write_text(json.dumps(original))
    security('list-keychains', '-d', 'user', '-s', keychain, *[p for p in original if p != keychain])


def restore(state):
    original = json.loads(state.read_text())
    if not isinstance(original, list) or not all(isinstance(p, str) for p in original):
        raise ValueError('Invalid saved keychain search list')
    security('list-keychains', '-d', 'user', '-s', *original)


def check(keychain, fingerprint):
    if not re.fullmatch(r'[A-Fa-f0-9]{40}', fingerprint):
        raise ValueError('APPLE_SIGNING_IDENTITY must be a 40-character certificate SHA-1 fingerprint')
    fingerprint = fingerprint.upper()
    certificates = security('find-certificate', '-a', '-Z', keychain).upper()
    if not re.search(r'SHA-1 HASH:\s*' + fingerprint + r'\b', certificates):
        raise ValueError('Imported P12 does not contain APPLE_SIGNING_IDENTITY. '
                         'Export the selected Developer ID Application identity and update APPLE_CERTIFICATE_P12_BASE64.')
    identities = security('find-identity', '-p', 'codesigning', keychain).upper()
    if fingerprint not in identities:
        raise ValueError('Selected certificate has no matching private key in the imported P12. '
                         'Export the certificate together with its private key from My Certificates.')
    valid = security('find-identity', '-v', '-p', 'codesigning', keychain).upper()
    if fingerprint not in valid:
        raise ValueError('Certificate and private key are present, but the signing identity is not valid. '
                         'Check certificate expiration, revocation and the Developer ID intermediate chain.')
    print('Selected signing certificate and matching private key form a valid signing identity.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('register', 'restore', 'check'))
    parser.add_argument('--keychain')
    parser.add_argument('--state', type=Path)
    parser.add_argument('--identity')
    args = parser.parse_args()
    try:
        if args.command == 'register':
            if not args.keychain or args.state is None:
                raise ValueError('Missing keychain or state path')
            register(args.keychain, args.state)
        elif args.command == 'restore':
            if args.state is None:
                raise ValueError('Missing state path')
            restore(args.state)
        else:
            if not args.keychain or not args.identity:
                raise ValueError('Missing keychain or identity')
            check(args.keychain, args.identity)
    except (ValueError, OSError) as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
