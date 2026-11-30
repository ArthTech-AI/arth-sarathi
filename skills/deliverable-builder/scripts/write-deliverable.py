#!/usr/bin/env python3
"""Create or explicitly replace one approved, client-scoped deliverable."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import sys

TYPES = {'final-report', 'status-update', 'board-deck', 'implementation-guide',
         'training-plan', 'change-management', 'data-strategy'}
CLIENT = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?\Z')
VERSION = re.compile(r'(?im)^\*\*Version:\*\*\s*(\d+)\.(\d+)\s*$')
CHANGELOG = re.compile(r'(?im)^##?\s+Change Log\s*$')


def destination(project: Path, client: str, deliverable_type: str) -> Path:
    if not CLIENT.fullmatch(client):
        raise ValueError('Client name must be a lowercase slug with letters, digits, and internal hyphens.')
    if deliverable_type not in TYPES:
        raise ValueError('Unsupported deliverable type.')
    root = project.resolve()
    dest = root / 'clients' / client / 'deliverables' / f'{deliverable_type}.md'
    current = root
    for part in dest.relative_to(root).parts[:-1]:
        current /= part
        if current.is_symlink():
            raise ValueError('Refusing a symlink in the client deliverable path.')
    if not dest.parent.resolve().is_relative_to(root):
        raise ValueError('Deliverable path escapes the project root.')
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
            raise ValueError('Refusing a non-directory or symlink in the client deliverable path.')


def write_new(dest: Path, data: bytes) -> None:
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


def parse_version(data: bytes):
    try:
        match = VERSION.search(data.decode('utf-8'))
    except UnicodeDecodeError:
        return None
    return tuple(map(int, match.groups())) if match else None


def write_replacement(dest: Path, data: bytes, expected: str) -> None:
    flags = os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    fd = os.open(dest, flags)
    with os.fdopen(fd, 'r+b') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Existing deliverable is not a regular file.')
        original = stream.read()
        actual = hashlib.sha256(original).hexdigest()
        if actual != expected:
            raise ValueError(f'Existing deliverable changed since review (sha256 {actual}); review it again.')
        old_version, new_version = parse_version(original), parse_version(data)
        if not old_version or not new_version or new_version <= old_version:
            raise ValueError('Replacement must contain a valid version higher than the existing deliverable.')
        changelog = CHANGELOG.search(data.decode('utf-8'))
        if not changelog or changelog.start() > 2000:
            raise ValueError('Replacement must include a Change Log section near the top.')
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
    parser.add_argument('--input', type=Path, required=True, help='Reviewed Markdown content')
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument('--authorize-create', action='store_true', help='Direct approval to create the new file')
    auth.add_argument('--authorize-overwrite', action='store_true', help='Separate direct approval to replace this file')
    parser.add_argument('--expected-sha256', help='Required approved hash of existing file for replacement')
    args = parser.parse_args()
    try:
        root = args.project.resolve(strict=True)
        dest = destination(root, args.client, args.type)
        data = args.input.read_bytes()
        if not data:
            raise ValueError('Refusing to write an empty deliverable.')
        if args.authorize_create:
            if args.expected_sha256:
                raise ValueError('--expected-sha256 is only valid with --authorize-overwrite.')
            if parse_version(data) != (1, 0):
                raise ValueError('New deliverables must start at version 1.0.')
            ensure_parent(root, dest.parent)
            write_new(dest, data)
        else:
            if not re.fullmatch(r'[0-9a-f]{64}', args.expected_sha256 or ''):
                raise ValueError('Overwrite requires the reviewed file SHA256.')
            if dest.is_symlink() or not dest.is_file():
                raise ValueError('No regular deliverable exists at the approved path to replace.')
            write_replacement(dest, data, args.expected_sha256)
        print(f'Wrote {dest.relative_to(root)}')
        return 0
    except (OSError, ValueError) as error:
        print(f'deliverable-builder: {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
