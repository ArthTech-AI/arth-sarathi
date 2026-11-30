#!/usr/bin/env python3
"""term-scan.py: scan a directory tree for internal terms or secret patterns.

Used by scripts/check-visibility.sh (run as `python3 -I`). Standard library only.

  term-scan.py --mode terms   --terms FILE [--allow TSV] [--prefix P] DIR
  term-scan.py --mode secrets [--prefix P] DIR

Output, one tab-separated line per finding:  <rule>\t<relative file>\t<line>\t<detail>
Exit: 0 scan finished (findings or not), 2 a file or the terms file could not be read.
It never prints a matched secret or a matched term; only the pattern name or the
terms-file line number.

Normalisation applied before term matching (so disguised names are caught):
  1. Unicode NFKC (full-width letters, ligatures, compatibility forms -> ASCII)
  2. zero-width characters removed: U+200B..U+200D, U+2060, U+FEFF
  3. lower-cased, then a small Cyrillic/Greek Latin-lookalike map (HOMOGLYPHS)
The original file and line are always reported. A second pass joins each line with
the next (whitespace and markdown emphasis * _ ` ~ stripped at the join) to catch
a name split across a line break; only matches that cross the join are reported.
In-word emphasis markers (* _ ` ~ between letters) are also removed in a second
matching copy used for both passes; the original text is matched too and the
original line is the one reported. Secrets are matched on the NFKC + zero-width-stripped text (case kept).
"""
import os
import re
import sys
import unicodedata

ZERO_WIDTH = dict.fromkeys([0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF])
# Latin lookalikes only (lower case; text is lower-cased first). Kept small on purpose.
HOMOGLYPHS = {
    # Cyrillic
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y",
    "і": "i", "ј": "j", "ѕ": "s", "һ": "h", "ԁ": "d", "ԛ": "q", "ԝ": "w",
    "к": "k", "м": "m", "н": "h", "т": "t", "в": "b", "ѵ": "v", "ӏ": "l",
    # Greek
    "α": "a", "β": "b", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "γ": "y", "η": "n", "μ": "u",
}
HOMO_TABLE = {ord(k): v for k, v in HOMOGLYPHS.items()}

SECRETS = [
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")),
    ("github-token", re.compile(r"ghp_[A-Za-z0-9]{20,}")),
    ("github-pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("openai-key", re.compile(r"sk-proj-[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{48,}")),
    ("slack-token", re.compile(r"xox[abpr]-[A-Za-z0-9-]{10,}")),
    ("stripe-key", re.compile(r"[sr]k_live_[A-Za-z0-9]{16,}")),
    ("google-api-key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("fireworks-key", re.compile(r"fw_[A-Za-z0-9]{20,}")),
]
# Documented placeholder shapes: the part after the prefix is only x/X, dots,
# underscores/dashes or an ellipsis, e.g. sk-ant-..., sk-ant-xxx, ghp_xxxxxxxx.
PLACEHOLDER = re.compile(r"^(?:[xX.…_-]|<[^<>]*>)*$")
PREFIX = re.compile(r"^(sk-ant-|sk-proj-|sk-|xox[abpr]-|sk_live_|rk_live_|AIza|eyJ|fw_|ghp_|github_pat_|AKIA)")


def base(text):
    return unicodedata.normalize("NFKC", text).translate(ZERO_WIDTH)


INWORD_EMPH = re.compile(r"(?<=[a-z0-9])[*_`~]+(?=[a-z0-9])")


def unemph(text):
    """Matching copy only: drop emphasis markers between letters (Fo**o**Bar)."""
    return INWORD_EMPH.sub("", text)


def fold(text):
    return base(text).lower().translate(HOMO_TABLE)


def is_placeholder(name, tok):
    if name == "private-key":
        return False
    m = PREFIX.match(tok)
    return bool(m) and bool(PLACEHOLDER.match(tok[m.end():]))


def load_terms(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for n, raw in enumerate(fh, 1):
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            out.append((n, re.compile(s, re.IGNORECASE)))
    if not out:
        raise ValueError("terms file has no terms")
    return out


def load_allow(path):
    ent = []
    if path:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.rstrip("\n")
                if "\t" in raw:
                    f, ph = raw.split("\t", 1)
                    ent.append((f, fold(ph)))
    return ent


def allowed_phrases(allow, label):
    out = []
    for f, ph in allow:
        if f.startswith("*/"):
            if "/" in label and label.split("/", 1)[1] == f[2:]:
                out.append(ph)
        elif label == f:
            out.append(ph)
    return out


def walk(root):
    for d, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        for name in sorted(files):
            p = os.path.join(d, name)
            if os.path.islink(p):
                continue
            yield p


def read_lines(p):
    with open(p, "rb") as fh:
        data = fh.read()
    return data.decode("utf-8", errors="replace").splitlines()


def scan_terms(root, terms, allow, prefix):
    for p in walk(root):
        rel = os.path.relpath(p, root)
        phrases = allowed_phrases(allow, prefix + rel)
        lines = [fold(x) for x in read_lines(p)]
        for ph in phrases:
            lines = [x.replace(ph, " ") for x in lines]
        plain = lines
        lines = [unemph(x) for x in plain]
        for i, line in enumerate(plain):
            for n, rx in terms:
                if rx.search(line) or rx.search(lines[i]):
                    yield ("internal-term", rel, i + 1, "internal name (terms-file line %d)" % n)
        for i in range(len(lines) - 1):
            a = re.sub(r"[\s*_`~]+$", "", lines[i])
            b = re.sub(r"^[\s*_`~]+", "", lines[i + 1])
            if not a or not b:
                continue
            joined = a + b
            for n, rx in terms:
                for m in rx.finditer(joined):
                    if m.start() < len(a) < m.end():
                        yield ("internal-term", rel, i + 1,
                               "internal name split across lines %d-%d (terms-file line %d)" % (i + 1, i + 2, n))
                        break


def scan_secrets(root):
    for p in walk(root):
        rel = os.path.relpath(p, root)
        for i, raw in enumerate(read_lines(p)):
            line = base(raw)
            for name, rx in SECRETS:
                for m in rx.finditer(line):
                    if not is_placeholder(name, m.group(0)):
                        yield ("secret-pattern", rel, i + 1, "%s pattern (value not shown)" % name)
                        break


def main(argv):
    mode = terms = allow = None
    prefix = ""
    args = list(argv)
    root = None
    while args:
        a = args.pop(0)
        if a == "--mode":
            mode = args.pop(0)
        elif a == "--terms":
            terms = args.pop(0)
        elif a == "--allow":
            allow = args.pop(0)
        elif a == "--prefix":
            prefix = args.pop(0)
        else:
            root = a
    if mode not in ("terms", "secrets") or not root or not os.path.isdir(root):
        print("term-scan: bad arguments", file=sys.stderr)
        return 2
    try:
        if mode == "terms":
            gen = scan_terms(root, load_terms(terms), load_allow(allow), prefix)
        else:
            gen = scan_secrets(root)
        for r, f, ln, d in gen:
            print("%s\t%s\t%d\t%s" % (r, f, ln, d))
    except (OSError, ValueError, re.error, IndexError) as e:
        print("term-scan: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
