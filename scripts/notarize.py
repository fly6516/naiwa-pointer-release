"""Submit once, report progress, and retain public notarization diagnostics."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import time


def positive_seconds(value):
    result = float(value)
    if not 0 < result <= 86400:
        raise argparse.ArgumentTypeError('Expected seconds between 0 and 86400')
    return result


def run(args):
    credentials = ['--key', args.key, '--key-id', args.key_id, '--issuer', args.issuer]

    def request(command, *arguments):
        try:
            result = subprocess.run(
                ['xcrun', 'notarytool', command, *arguments, *credentials, '--output-format', 'json'],
                capture_output=True, text=True, timeout=300 if command == 'submit' else 60,
            )
        except subprocess.TimeoutExpired:
            raise SystemExit(f'notarytool {command} request timed out; check Apple service connectivity') from None
        try:
            response = json.loads(result.stdout)
            if not isinstance(response, dict):
                raise ValueError('Expected an object')
        except (ValueError, TypeError):
            raise SystemExit(f'notarytool {command} returned no valid JSON (exit {result.returncode}); '
                             'check Apple service connectivity and API credentials') from None
        if result.returncode:
            raise SystemExit(f'notarytool {command} failed: {response.get("message", "unknown error")}')
        return response

    args.receipt.parent.mkdir(parents=True, exist_ok=True)
    print(f'==> Submitting {Path(args.artifact).name} for notarization', flush=True)
    submission = request('submit', args.artifact)
    submission_id = submission.get('id')
    if not isinstance(submission_id, str) or not submission_id:
        raise SystemExit('Apple did not return a notarization submission ID')
    args.receipt.write_text(json.dumps(submission, indent=2) + '\n')
    print(f'Notarization submission: {submission_id}', flush=True)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a') as stream:
            stream.write(f'\nNotarization `{Path(args.artifact).name}`: `{submission_id}`\n')

    started = time.monotonic()
    while True:
        receipt = request('info', submission_id)
        if receipt.get('id') != submission_id:
            raise SystemExit('Apple returned a different notarization submission ID')
        args.receipt.write_text(json.dumps(receipt, indent=2) + '\n')
        status = receipt.get('status')
        elapsed = time.monotonic() - started
        print(f'Notarization: {submission_id} — {status} ({int(elapsed)}s elapsed)', flush=True)
        if status == 'Accepted':
            return
        if status != 'In Progress':
            diagnostic = request('log', submission_id)
            args.receipt.with_name(args.receipt.stem + '-log.json').write_text(
                json.dumps(diagnostic, indent=2) + '\n')
            print(json.dumps(diagnostic, indent=2), flush=True)
            raise SystemExit(f'Notarization {status}: {submission_id}; see Apple diagnostic log')
        if elapsed >= args.timeout:
            raise SystemExit(f'Notarization wait timed out: {submission_id} is still In Progress. '
                             'Apple continues processing; query this ID before submitting again.')
        time.sleep(min(args.poll_interval, args.timeout - elapsed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifact', required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--key-id', required=True)
    parser.add_argument('--issuer', required=True)
    parser.add_argument('--timeout', type=positive_seconds, default=3600)
    parser.add_argument('--poll-interval', type=positive_seconds, default=60)
    run(parser.parse_args())


if __name__ == '__main__':
    main()
