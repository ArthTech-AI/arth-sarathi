#!/usr/bin/env python3
"""Create or explicitly replace one approved client architecture deliverable."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

TYPES = {'solution-design', 'technology-selection', 'implementation-plan', 'cost-model'}
CLIENT = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z')


def destination(project: Path, client: str, output_type: str) -> Path:
    if not CLIENT.fullmatch(client):
        raise ValueError('Client name must be a lowercase slug with letters, digits, and internal hyphens.')
    if output_type not in TYPES:
        raise ValueError('Unsupported solution architecture output type.')
    root = project.resolve()
    dest = root / 'clients' / client / 'architecture' / f'{output_type}.md'
    current = root
    for part in dest.relative_to(root).parts[:-1]:
        current /= part
        if current.is_symlink():
            raise ValueError('Refusing a symlink in the client architecture path.')
    if not dest.parent.resolve().is_relative_to(root):
        raise ValueError('Architecture output path escapes the project root.')
    return dest


def ensure_parent(root: Path, parent: Path) -> None:
    current = root
    for part in parent.relative_to(root).parts:
        current /= part
        try:
            current.mkdir()
        except FileExistsError:
            pass
        if current.is_symlink() or not current.is_dir():
            raise ValueError('Refusing a non-directory or symlink in the client architecture path.')


def create_new(dest: Path, data: bytes) -> None:
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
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


def replace_existing(dest: Path, data: bytes, expected_sha256: str) -> None:
    fd = os.open(dest, os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'r+b') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Existing deliverable must be a regular, unlinked file.')
        before = stream.read()
        actual = hashlib.sha256(before).hexdigest()
        if actual != expected_sha256:
            raise ValueError(f'Existing deliverable changed after review (sha256 {actual}); review it again.')
        stream.seek(0)
        stream.truncate()
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', type=Path, default=Path('.'))
    parser.add_argument('--client', required=True)
    parser.add_argument('--type', required=True, choices=sorted(TYPES))
    parser.add_argument('--input', type=Path, required=True, help='Complete reviewed Markdown content')
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument('--authorize-create', action='store_true', help='Direct approval to create a new file')
    auth.add_argument('--authorize-overwrite', action='store_true', help='Separate direct approval to replace this file')
    parser.add_argument('--expected-sha256', help='Required reviewed hash for explicit replacement')
    args = parser.parse_args()
    try:
        root = args.project.resolve(strict=True)
        dest = destination(root, args.client, args.type)
        data = args.input.read_bytes()
        if not data:
            raise ValueError('Refusing to write an empty architecture deliverable.')
        if args.authorize_create:
            if args.expected_sha256:
                raise ValueError('--expected-sha256 is only valid with --authorize-overwrite.')
            ensure_parent(root, dest.parent)
            create_new(dest, data)
        else:
            if not re.fullmatch(r'[0-9a-f]{64}', args.expected_sha256 or ''):
                raise ValueError('Replacement requires the approved current-file SHA256.')
            if dest.is_symlink() or not dest.is_file():
                raise ValueError('No regular file exists at the approved path to replace.')
            replace_existing(dest, data, args.expected_sha256)
        print(f'Wrote {dest.relative_to(root)}')
        return 0
    except (OSError, ValueError) as error:
        print(f'solution-architect: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
