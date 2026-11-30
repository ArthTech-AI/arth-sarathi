---
name: skills
description: "Browse the installed skill catalog — filter by category or keyword, see what each slash command does. Usage: /skills <category|keyword>"
user-invocable: true
arguments: "<category|keyword>"
priority: 50
---

# Skills Catalog

Show the user a catalog of the slash-command skills installed in this project,
grouped by category, with a one-line description of each. This is the on-demand
answer to "what can I run?" — the triage routing table appears once per session,
but `/skills` can be invoked any time.

## Usage

```
/skills                 # full catalog, grouped by category
/skills quality         # only the Quality category
/skills deploy          # keyword match across name + description
```

## How it works

Run the inline script below. It reads `portable.manifest` (the source of truth)
and each skill's frontmatter, so the catalog can never drift from what is actually
installed. It skips `user-invocable: false` skills (internal helpers). The optional
argument filters by category name OR by a keyword matched against skill name and
description.

After running it, present the output to the user as-is (it is already grouped and
formatted). If they passed a filter that matched nothing, say so and show the list
of available categories.

## Inline Bash

```bash
# $1 (optional) = category name or keyword filter
FILTER="${1:-}"
TOOLKIT="$HOME/.claude-agents"
[ -d "$TOOLKIT" ] || TOOLKIT="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")/../.." 2>/dev/null && pwd)"
MANIFEST="$TOOLKIT/portable.manifest"
INSTALL="$TOOLKIT/install.sh"
[ -f "$MANIFEST" ] || { echo "skills catalog: manifest not found at $MANIFEST"; exit 0; }

python3 - "$FILTER" "$MANIFEST" "$INSTALL" <<'PY'
import sys, os, re
flt = sys.argv[1].strip().lower()
manifest, install = sys.argv[2], sys.argv[3]
root = os.path.dirname(os.path.abspath(manifest))

def frontmatter(path):
    try:
        t = open(path, encoding="utf-8").read()
    except OSError:
        return {}
    m = re.match(r'^---\n(.*?)\n---', t, re.S)
    d = {}
    if m:
        for line in m.group(1).splitlines():
            if ':' in line:
                k, v = line.split(':', 1)
                d[k.strip()] = v.strip().strip('"').strip("'")
    return d

# Map skill path -> install.sh category (so grouping matches what installs it)
cat_of = {}
try:
    txt = open(install, encoding="utf-8").read()
    block = re.search(r'get_category_items\(\).*?\n}', txt, re.S)
    if block:
        for cat, items in re.findall(r'\n\s*([a-z]+)\)\s*\n\s*echo "([^"]*)"', block.group(0)):
            for it in items.split():
                if it.startswith("skills/"):
                    cat_of[it] = cat
except OSError:
    pass

groups = {}
for line in open(manifest, encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith('#'):
        continue
    parts = line.split()
    if parts[0] not in ("skill", "skill-dir"):
        continue
    rel = parts[1]
    src = os.path.join(root, rel if rel.endswith(".md") else os.path.join(rel, "SKILL.md"))
    fm = frontmatter(src)
    name = fm.get("name")
    if not name or fm.get("user-invocable", "true").lower() == "false":
        continue
    desc = re.split(r'\s*Usage:', fm.get("description", ""))[0].strip()
    cat = cat_of.get(rel, "other")
    if flt:
        hay = f"{name} {desc} {cat}".lower()
        if flt not in hay:
            continue
    groups.setdefault(cat, []).append((name, desc))

if not groups:
    print(f"No skills match '{flt}'." if flt else "No skills found.")
    cats = sorted(set(cat_of.values()))
    if cats:
        print("Categories: " + ", ".join(cats))
    sys.exit(0)

total = sum(len(v) for v in groups.values())
hdr = f"{total} skill" + ("s" if total != 1 else "")
print(f"## Skills catalog ({hdr}" + (f", filter: '{flt}'" if flt else "") + ")\n")
for cat in sorted(groups):
    print(f"### {cat.capitalize()}")
    for name, desc in sorted(groups[cat]):
        print(f"- `/{name}` — {desc}")
    print()
PY
```

## Related

- `/routing` — re-show the triage routing table and SPEED scoring rubric
- `/onboard` — full project briefing with prioritized next steps
- Skills reference: `customer-docs/docs/skills-reference.md`
