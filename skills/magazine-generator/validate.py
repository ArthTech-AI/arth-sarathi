#!/usr/bin/env python3
"""Validate the structural and privacy contract for a generated magazine."""
from html.parser import HTMLParser
from pathlib import Path
import re
import sys


class MagazineParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections = []
        self.dots = 0
        self.styles = 0
        self.scripts = 0
        self.script_external = False
        self.inline_handler = False
        self.inline_style = False
        self.head = False
        self.in_head = False
        self.in_body = False
        self.style_outside_head = False
        self.script_outside_body = False
        self.style_text = []
        self.script_text = []
        self.capture = None
        self.nav_labels = []
        self.font_stylesheets = []
        self.dark_panel_pages = set()
        self.current_section = None
        self.all_ids = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.inline_handler |= any(key.lower().startswith('on') for key in attrs)
        self.inline_style |= 'style' in attrs
        if tag == 'head':
            self.in_head = self.head = True
        if tag == 'body':
            self.in_body = True
        if tag == 'style':
            self.styles += 1
            self.style_outside_head |= not self.in_head
            self.capture = 'style'
        elif tag == 'script':
            self.scripts += 1
            self.script_external |= bool(attrs.get('src'))
            self.script_outside_body |= not self.in_body
            self.capture = 'script'
        if tag == 'link' and 'stylesheet' in attrs.get('rel', '').lower().split():
            self.font_stylesheets.append(attrs.get('href', ''))
        if attrs.get('id'):
            self.all_ids.append(attrs['id'])
        if tag == 'section':
            self.current_section = attrs.get('id', '')
            self.sections.append(self.current_section)
        if self.current_section and 'dark-panel' in attrs.get('class', '').split():
            self.dark_panel_pages.add(self.current_section)
        if tag == 'button' and 'dot' in attrs.get('class', '').split():
            self.dots += 1
        if tag == 'nav' and attrs.get('aria-label'):
            self.nav_labels.append(attrs['aria-label'])

    def handle_endtag(self, tag):
        if tag == 'head':
            self.in_head = False
        if tag == 'body':
            self.in_body = False
        if tag == 'section':
            self.current_section = None
        if (tag == 'style' and self.capture == 'style') or (tag == 'script' and self.capture == 'script'):
            self.capture = None

    def handle_data(self, data):
        if self.capture == 'style':
            self.style_text.append(data)
        elif self.capture == 'script':
            self.script_text.append(data)


def validate(path):
    text = Path(path).read_text(encoding='utf-8')
    parser = MagazineParser()
    parser.feed(text)
    css = '\n'.join(parser.style_text)
    js = '\n'.join(parser.script_text)
    issues = []
    wanted = [f'page-{n}' for n in range(10)]
    if parser.sections != wanted:
        issues.append('expected exactly ten sections with ids page-0 through page-9 in order')
    if len(parser.all_ids) != len(set(parser.all_ids)):
        issues.append('duplicate HTML id')
    if (parser.styles != 1 or not parser.head or parser.style_outside_head
            or '<head' not in text.lower() or '</head>' not in text.lower()):
        issues.append('expected one embedded style block in the document head')
    if parser.scripts != 1 or parser.script_external or parser.script_outside_body:
        issues.append('expected one inline script in the body and no external JavaScript')
    if parser.inline_handler or parser.inline_style:
        issues.append('inline event handlers and style attributes are forbidden')
    if not re.search(r'scroll-snap-type\s*:\s*x\s+mandatory', css):
        issues.append('missing horizontal mandatory scroll snapping')
    if parser.dots != 10 or 'page navigation' not in ' '.join(parser.nav_labels).lower():
        issues.append('expected ten dots in a labeled page-navigation nav')
    if not all(token in js for token in ('ArrowRight', 'ArrowLeft', 'touchstart', 'touchend')):
        issues.append('missing keyboard and touch navigation handlers')
    font_links = [href for href in parser.font_stylesheets if 'fonts.googleapis.com' in href.lower()]
    if len(font_links) != 1 or 'family=' not in font_links[0].lower() or '&family=' not in font_links[0].lower():
        issues.append('expected one Google Fonts stylesheet with both families in the head')
    if 'var(--dark)' not in re.sub(r'\s+', '', css):
        issues.append('dark-panel color must be defined and used')
    if len(parser.dark_panel_pages) < 3:
        issues.append('dark panels must appear on at least three distinct pages')
    if not re.search(r':root\s*\{[^}]*--primary\s*:', css, re.S) or any(
            not re.search(rf':root\s*\{{[^}}]*--{name}\s*:', css, re.S)
            for name in ('accent', 'dark', 'light', 'muted')):
        issues.append('expected primary, accent, dark, light, and muted CSS custom properties')
    if not re.search(r'font-size\s*:\s*(?:clamp\(\s*(?:8\d|9\d|1\d\d)|(?:8\d|9\d|1\d\d)\s*px)', css):
        issues.append('missing oversized metric typography (80px minimum)')
    if '[PLACEHOLDER]' in text or re.search(r'\[(?:PLACEHOLDER|TODO|INSERT [^]]+)\]', text, re.I):
        issues.append('unresolved placeholder leaked into output')
    if re.search(r'(?:sk-[A-Za-z0-9_-]{16,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9._-]{16,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)', text, re.I):
        issues.append('credential-shaped content detected')
    if re.search(r'(?:https?://(?:localhost|127\.\d+\.\d+\.\d+|[^/\s]+\.(?:internal|local|test))(?:[:/]|\b)|(?:postgres|mysql|mongodb)://[^\s"\']+)', text, re.I):
        issues.append('internal or database URL detected')
    if re.search(r'(?:/Users/[^\s"\'<>]+|/home/[^\s"\'<>]+|/private/(?:tmp|var)/[^\s"\'<>]+|[A-Za-z]:\\\\Users\\\\[^\s"\'<>]+)', text):
        issues.append('workstation path detected')
    return issues


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit('usage: validate.py MAGAZINE.html')
    errors = validate(sys.argv[1])
    if errors:
        print('\n'.join(f'FAIL: {error}' for error in errors), file=sys.stderr)
        raise SystemExit(1)
    print('PASS: magazine structure, navigation, and privacy checks')
