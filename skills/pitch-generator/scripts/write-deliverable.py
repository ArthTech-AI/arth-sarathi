#!/usr/bin/env python3
"""Write an approved pitch deliverable to its one supported client output path."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

FILES = {
    'proposal': 'full-proposal.md',
    'exec-summary': 'executive-summary.md',
    'deck-outline': 'deck-outline.md',
}
CLIENT = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z')


def target_path(root: Path, client: str, output_format: str) -> Path:
    if not CLIENT.fullmatch(client):
        raise ValueError('Client name must be a lowercase slug using letters, digits, and internal hyphens.')
    if output_format not in FILES:
        raise ValueError('Unsupported format.')
    root = root.resolve()
    client_root = root / 'clients' / client
    dest = client_root / 'proposals' / FILES[output_format]
    current = root
    for part in dest.relative_to(root).parts[:-1]:
        current /= part
        if current.is_symlink():
            raise ValueError('Refusing a symlink in the client output path.')
    if not dest.parent.resolve().is_relative_to(root):
        raise ValueError('Output path escapes the project root.')
    return dest


def ensure_parent(root: Path, parent: Path) -> None:
    current = root
    for part in parent.relative_to(root).parts:
        current = current / part
        try:
            current.mkdir()
        except FileExistsError:
            pass
        if current.is_symlink() or not current.is_dir():
            raise ValueError('Refusing a non-directory or symlink in the client output path.')


def write_new(dest: Path, data: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(dest, flags, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            dest.unlink()
        except OSError:
            pass
        raise


def write_replacement(dest: Path, data: bytes, expected: str) -> None:
    flags = os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(dest, flags)
    with os.fdopen(fd, 'r+b') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError('Existing deliverable is not a regular file.')
        existing = stream.read()
        actual = hashlib.sha256(existing).hexdigest()
        if actual != expected:
            raise ValueError(f'Existing deliverable changed since review (sha256 {actual}); review it again before replacement.')
        stream.seek(0)
        stream.truncate()
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path('.'))
    parser.add_argument('--client', required=True)
    parser.add_argument('--format', required=True, choices=FILES)
    parser.add_argument('--input', type=Path, required=True, help='Reviewed Markdown content prepared for this deliverable.')
    authorization = parser.add_mutually_exclusive_group(required=True)
    authorization.add_argument('--authorize-create', action='store_true', help='User explicitly authorized creating this new path.')
    authorization.add_argument('--authorize-overwrite', action='store_true', help='User explicitly authorized replacing this existing path.')
    parser.add_argument('--expected-sha256', help='Required current-file hash when overwriting a reviewed existing deliverable.')
    args = parser.parse_args()
    try:
        root = args.project.resolve(strict=True)
        dest = target_path(root, args.client, args.format)
        data = args.input.read_bytes()
        if not data:
            raise ValueError('Refusing to write an empty deliverable.')
        if args.authorize_create:
            if args.expected_sha256:
                raise ValueError('--expected-sha256 is only valid with --authorize-overwrite.')
            ensure_parent(root, dest.parent)
            write_new(dest, data)
        else:
            if not re.fullmatch(r'[0-9a-f]{64}', args.expected_sha256 or ''):
                raise ValueError('Overwrite requires the sha256 observed after the user approved this exact deliverable.')
            if dest.is_symlink() or not dest.is_file():
                raise ValueError('No regular deliverable exists at the approved path to overwrite.')
            write_replacement(dest, data, args.expected_sha256)
        print(f'Wrote {dest.relative_to(root)}')
        return 0
    except (OSError, ValueError) as error:
        print(f'pitch-generator: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
