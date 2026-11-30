#!/usr/bin/env python3
"""Remove common secrets and internal paths from a shareable text artifact."""
import argparse
import ipaddress
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit


SECRET_ASSIGNMENT = re.compile(
    r'(?i)(\b[\w-]*(?:api[_-]?key|access[_-]?token|client[_-]?secret|secret|password|passwd|token)\b\s*[:=]\s*)'
    r'(?:"[^"\n]*"|\'[^\'\n]*\'|[^\s,;]+)')
BEARER = re.compile(r'(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}')
TOKEN = re.compile(r'(?i)\b(?:sk|rk|ghp|gho|ghu|ghs|github_pat|xox[baprs])[-_][A-Za-z0-9_-]{8,}\b')
JWT = re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b')
AWS_KEY = re.compile(r'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b')
PRIVATE_KEY = re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----', re.S)
DATABASE_URL = re.compile(r'(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|jdbc):[^\s<>"\']+')
HTML_COMMENT = re.compile(r'<!--.*?-->', re.S)
FRONTMATTER = re.compile(r'\A---\s*\n.*?\n---\s*(?:\n|$)', re.S)
URL = re.compile(r'https?://[^\s<>"\']+', re.I)
POSIX_PATH = re.compile(r"(?<![\w:/])/(?:[^/\s<>\"'`),;]+/)+[^/\s<>\"'`),;]+")
WINDOWS_PATH = re.compile(r'\b[A-Za-z]:\\(?:[^\s<>"\'`),;]+\\?)+')
CLAUDE_PATH = re.compile(r'(?<![\w/])\.claude/[^\s<>"\'`),;]*')


def _redact_url(match):
    value = match.group(0)
    trailing = ''
    while value and value[-1] in '.,;:!?':
        trailing = value[-1] + trailing
        value = value[:-1]
    try:
        host = (urlsplit(value).hostname or '').lower().rstrip('.')
        private_ip = ipaddress.ip_address(host).is_private
    except ValueError:
        private_ip = False
        host = (urlsplit(value).hostname or '').lower().rstrip('.')
    parsed = urlsplit(value)
    internal = (host in {'localhost', 'localhost.localdomain'} or host.endswith(('.local', '.internal', '.lan'))
                or 'staging' in host or private_ip or parsed.username is not None or parsed.password is not None)
    return ('[internal URL]' if internal else value) + trailing


def _redact_path(match):
    value = match.group(0).replace('\\', '/')
    pieces = [part for part in value.split('/') if part]
    anchors = {'src', 'app', 'lib', 'tests', 'test', 'docs', 'packages', 'services',
               'backend', 'frontend', 'server', 'client'}
    for index, piece in enumerate(pieces):
        if piece.lower() in anchors:
            return '/'.join(pieces[index:])
    return '[local path]'


def sanitize_text(text):
    """Sanitize plain text or Markdown while retaining its useful relative content."""
    text = FRONTMATTER.sub('', text, count=1)
    text = HTML_COMMENT.sub('', text)
    text = PRIVATE_KEY.sub('[REDACTED PRIVATE KEY]', text)
    text = SECRET_ASSIGNMENT.sub(r'\1[REDACTED]', text)
    text = BEARER.sub(r'\1[REDACTED]', text)
    text = JWT.sub('[REDACTED TOKEN]', text)
    text = TOKEN.sub('[REDACTED TOKEN]', text)
    text = AWS_KEY.sub('[REDACTED TOKEN]', text)
    text = DATABASE_URL.sub('[internal URL]', text)
    text = URL.sub(_redact_url, text)
    text = POSIX_PATH.sub(_redact_path, text)
    text = WINDOWS_PATH.sub(_redact_path, text)
    text = CLAUDE_PATH.sub('[toolkit path]', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip() + ('\n' if text.strip() else '')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', help='Artifact or generated output to sanitize.')
    parser.add_argument('--in-place', action='store_true', help='Safely replace the file with sanitized text.')
    args = parser.parse_args()
    path = Path(args.path)
    if path.is_symlink() or not path.is_file():
        parser.error('Expected a regular, non-symlink file.')
    try:
        original = path.read_text(encoding='utf-8')
    except (OSError, UnicodeError) as error:
        parser.error(str(error))
    sanitized = sanitize_text(original)
    if not args.in_place:
        print(sanitized, end='')
        return
    if path.resolve() == Path(__file__).resolve():
        parser.error('Refusing to replace the sanitizer itself.')
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix='.arth-share-', dir=path.parent)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(sanitized)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


if __name__ == '__main__':
    main()
