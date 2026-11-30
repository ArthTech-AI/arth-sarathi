#!/usr/bin/env bash
# compile-harness.sh — Compile the markdown skill source to non-Claude harnesses.
#
# Roadmap Horizon 2.6 ("multi-harness output"): the skills are markdown-first, so
# Native packaging is only the first migration step. Skill bodies can still
# depend on Claude tools, paths, models, and hooks; Codex emits an audit report.
#
# Targets (user-invocable skills only):
#   cursor   → <out>/.cursor/rules/<name>.mdc        (MDC: description + alwaysApply)
#   codex    → <out>/.agents/skills/<name>/SKILL.md (native skills + resources)
#   gemini   → <out>/.gemini/commands/<name>.toml    (Gemini CLI custom command)
#   copilot  → <out>/.github/prompts/<name>.prompt.md(GitHub Copilot prompt file)
#
# Usage:
#   scripts/compile-harness.sh --harness cursor|codex|gemini|copilot|all [--out DIR] [--dry-run]
#
# Default out: dist/harness/<harness>/

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MANIFEST="$SCRIPT_DIR/portable.manifest"
HARNESS=""
OUT_BASE="$SCRIPT_DIR/dist/harness"
DRY=0

while [ $# -gt 0 ]; do
    case "$1" in
        --harness) HARNESS="${2:?--harness requires a value}"; shift 2 ;;
        --out)     OUT_BASE="${2:?--out requires a value}"; shift 2 ;;
        --dry-run) DRY=1; shift ;;
        -h|--help) grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown arg: $1" >&2; exit 2 ;;
    esac
done

[ -n "$HARNESS" ] || { echo "ERROR: --harness required (cursor|codex|gemini|copilot|all)" >&2; exit 2; }

case "$HARNESS" in
    cursor|codex|gemini|copilot) HARNESSES="$HARNESS" ;;
    all) HARNESSES="cursor codex gemini copilot" ;;
    *) echo "ERROR: unknown harness '$HARNESS'" >&2; exit 2 ;;
esac

for h in $HARNESSES; do
    OUT="$OUT_BASE/$h"
    [ "$DRY" = 1 ] || mkdir -p "$OUT"
    count=$(MANIFEST="$MANIFEST" SKILL_ROOT="$SCRIPT_DIR" OUT="$OUT" HARNESS="$h" DRY="$DRY" python3 - <<'PY'
import json, os, re, shutil, sys

manifest = os.environ["MANIFEST"]
root = os.environ["SKILL_ROOT"]
out = os.environ["OUT"]
harness = os.environ["HARNESS"]
dry = os.environ["DRY"] == "1"
audit = []
runtime = open(os.path.join(root, "skills/_lib/codex-runtime.md"), encoding="utf-8").read() if harness == "codex" else ""
support_path = os.path.join(root, "codex-support.json")
support = {}
if harness == 'codex' and os.path.isfile(support_path):
    support = json.load(open(support_path, encoding='utf-8'))['skills']

# These are migration signals, not proof of compatibility or completeness.
signals = {
    "claude-paths": r"\.claude(?:/|\b)|CLAUDE\.md|CLAUDE_PROJECT_DIR|CLAUDE_PLUGIN_ROOT|CLAUDE_AGENTS",
    "claude-session": r"CLAUDE_SESSION_ID|CLAUDE_CODE_",
    "claude-tools": r"\b(?:AskUserQuestion|TaskCreate|TaskUpdate|TaskList|TaskOutput|TeamCreate|SendMessage|subagent_type)\b|\bTask\s*\(",
    "claude-models": r"\b(?:haiku|sonnet|opus)\b",
    "claude-cli": r"\bclaude\s+(?:-\S+|mcp|plugin)|/plugin\b",
}

def dependencies(text):
    return sorted(key for key, pattern in signals.items()
                  if re.search(pattern, text, re.I))

def copy_resources(src_dir, dest_dir):
    # Source checkouts contain self-referential symlinks. Never follow them.
    for base, dirs, files in os.walk(src_dir, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.')
                         and d not in ('__pycache__', 'node_modules')
                         and not os.path.islink(os.path.join(base, d)))
        for filename in sorted(files):
            source = os.path.join(base, filename)
            if filename.startswith('.') or os.path.islink(source):
                continue
            if base == src_dir and filename == 'SKILL.md':
                continue
            target = os.path.join(dest_dir, os.path.relpath(source, src_dir))
            if not dry:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(source, target)

def split_md(path):
    t = open(path, encoding="utf-8").read()
    m = re.match(r'^---\n(.*?)\n---\n?(.*)$', t, re.S)
    fm, body = {}, t
    if m:
        for line in m.group(1).splitlines():
            if ':' in line:
                k, v = line.split(':', 1)
                fm[k.strip()] = v.strip().strip('"').strip("'")
        body = m.group(2)
    return fm, body.strip()

def write(path, content):
    if dry:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

def contained(base, relative):
    if os.path.isabs(relative) or '..' in relative.split('/'):
        sys.exit(f'Invalid Codex resource path: {relative}')
    resolved = os.path.realpath(os.path.join(base, relative))
    if os.path.commonpath([os.path.realpath(base), resolved]) != os.path.realpath(base):
        sys.exit(f'Codex resource escapes package: {relative}')
    return resolved

# target subdir + emitter per harness
def emit(name, desc, body):
    if harness == "cursor":
        p = os.path.join(out, ".cursor", "rules", f"{name}.mdc")
        write(p, f"---\ndescription: {desc}\nalwaysApply: false\n---\n\n{body}\n")
    elif harness == "codex":
        p = os.path.join(out, ".agents", "skills", name, "SKILL.md")
        # JSON strings are valid YAML scalars, including colons and quotes.
        status = support.get(name, {}).get('status', 'compatibility-adapted')
        note = f"<!-- Generated by Arth. Codex status: {status}; see codex-parity.json for verification scope. -->\n\n"
        write(p, f"---\nname: {json.dumps(name)}\ndescription: {json.dumps(desc)}\n---\n\n{note}{body}\n")
        # Explicit invocation is available; don't auto-select unported workflows.
        write(os.path.join(os.path.dirname(p), "agents", "openai.yaml"),
              "policy:\n  allow_implicit_invocation: false\n")
    elif harness == "gemini":
        p = os.path.join(out, ".gemini", "commands", f"{name}.toml")
        esc = body.replace('\\', '\\\\').replace('"""', '\\"\\"\\"')
        d = desc.replace('"', '\\"')
        write(p, f'description = "{d}"\nprompt = """\n{esc}\n"""\n')
    elif harness == "copilot":
        p = os.path.join(out, ".github", "prompts", f"{name}.prompt.md")
        write(p, f"---\nmode: agent\ndescription: {desc}\n---\n\n{body}\n")

categories = {}
if harness == 'codex':
    install_text = open(os.path.join(root, 'install.sh'), encoding='utf-8').read()
    block = re.search(r'get_category_items\(\).*?\n}', install_text, re.S)
    if block:
        for category, paths in re.findall(r'\n\s*([a-z]+)\)\s*\n\s*echo "([^"]*)"', block.group(0)):
            for item in paths.split():
                categories[item] = category
n = 0
for line in open(manifest, encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith('#'):
        continue
    parts = line.split()
    rel = parts[1]
    if harness == "codex":
        audit.append({"type": parts[0], "source": rel, "status": "not-exported",
                      "category": categories.get(rel, 'other') if harness == 'codex' else 'other'})
    if harness == "codex" and parts[0] == "agent":
        fm, agent_body = split_md(contained(root, rel))
        source_name = fm.get("name", "")
        name = source_name.replace(":", "-")
        if not re.fullmatch(r'[a-z0-9-]+', name) or not fm.get('description'):
            sys.exit(f'Invalid agent metadata: {rel}')
        # JSON basic strings are TOML-compatible. No Claude model/tools/effort,
        # sandbox or credential overrides: inherit the parent Codex session.
        fields = {'name': name, 'description': fm['description'],
                  'developer_instructions': runtime + '\n\n# Shared specialist procedure\n\n' + agent_body}
        write(os.path.join(out, '.codex', 'agents', name + '.toml'),
              '\n'.join(key + ' = ' + json.dumps(value, ensure_ascii=False) for key, value in fields.items()) + '\n')
        audit[-1].update(name=name, source_name=source_name, status='native-agent', category=categories.get(rel, 'other'), dependencies=dependencies(agent_body),
                         verification='Configuration and source preservation validated; specialist behavior requires runtime acceptance.')
        continue
    if parts[0] not in ("skill", "skill-dir"):
        continue
    src = os.path.join(root, rel if rel.endswith(".md") else os.path.join(rel, "SKILL.md"))
    if not os.path.isfile(src):
        if harness == "codex":
            audit[-1]["status"] = "missing-source"
        continue
    fm, body = split_md(src)
    name = fm.get("name")
    if harness == "codex":
        audit[-1]["dependencies"] = dependencies(body)
        # Include helper/reference dependencies, not just the entry point.
        if parts[0] == "skill-dir":
            resource_text = []
            for base, dirs, files in os.walk(os.path.dirname(src), followlinks=False):
                dirs[:] = [d for d in dirs if not d.startswith('.')
                           and d not in ('node_modules', '__pycache__')
                           and not os.path.islink(os.path.join(base, d))]
                for filename in files:
                    path = os.path.join(base, filename)
                    if not os.path.islink(path) and filename.endswith(('.md', '.sh', '.py', '.json', '.yaml')):
                        with open(path, encoding='utf-8', errors='replace') as resource:
                            resource_text.append(resource.read())
            audit[-1]["dependencies"] = dependencies(body + '\n' + '\n'.join(resource_text))
    if not name or fm.get("user-invocable", "true").lower() == "false":
        if harness == "codex":
            audit[-1]["status"] = "support-only"
            if parts[0] == "skill-dir":
                copy_resources(os.path.dirname(src), os.path.join(out, ".agents", "skills", os.path.basename(os.path.dirname(src))))
        continue
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
        sys.exit(f"Invalid skill name in {src}: {name!r}")
    desc = re.split(r'\s*Usage:', fm.get("description", ""))[0].strip()
    if harness == "codex":
        if parts[0] == "skill-dir":
            copy_resources(os.path.dirname(src), os.path.join(out, ".agents", "skills", name))
        audit[-1].update(name=name, status="compatibility-adapted",
                        verification="Source-preserving runtime adapter; explicit preview only, not behavior-certified.")
        dest_dir = os.path.join(out, '.agents', 'skills', name)
        write(os.path.join(dest_dir, 'references', 'arth-source.md'), body + '\n')
        write(os.path.join(dest_dir, 'references', 'codex-runtime.md'), runtime)
        if name not in support:
            body = (f"# {name} in Codex\n\n"
                    "Read [the Codex runtime mapping](references/codex-runtime.md), then "
                    "[the complete shared procedure](references/arth-source.md). Execute its "
                    "requested mode with the mapping applied. Resolve original relative resources "
                    "from this skill directory. Report unavailable required capabilities explicitly. "
                    "This compatibility workflow is preview, not runtime-certified.\n")
        if name in support:
            if support[name]['status'] not in ('adapted', 'adapted-preview'):
                sys.exit(f'Unsupported Codex support status for {name}')
            audit[-1].update(support[name])
            config = support[name]
            if 'description' in config:
                if not isinstance(config['description'], str) or not config['description'].strip():
                    sys.exit(f'Invalid Codex description for {name}')
                desc = config['description'].strip()
            if config.get('body'):
                with open(contained(root, config['body']), encoding='utf-8') as adapted:
                    body = adapted.read().strip()
                audit[-1]['source_dependencies'] = audit[-1]['dependencies']
                audit[-1]['dependencies'] = dependencies(body)
            for destination, source in config.get('resources', {}).items():
                source_path = contained(root, source)
                target_path = contained(os.path.join(out, '.agents', 'skills', name), destination)
                if not dry:
                    os.makedirs(os.path.dirname(target_path), exist_ok=True)
                    shutil.copy2(source_path, target_path)
    if harness == "codex":
        body = ("Before executing, if `.claude/extensions/.enabled.json` exists, run "
                "`bash .agents/skills/_lib/extensions-context.sh " + name + "` from the "
                "project root. Read the applicable rules and shared waivers it returns, "
                "and apply them to this workflow and delegated tasks. Read full referenced "
                "rule files when the summary is truncated. Enabling a pack is not proof "
                "that its rules passed; retain actual review evidence.\n\n" + body)
    if harness == 'codex':
        audit[-1].update(description=desc, category=categories.get(rel, 'other'))
    emit(name, desc, body)
    n += 1
if harness == "codex":
    # Some support-only skill directories also expose a dedicated Codex
    # workflow. Keep the Claude infrastructure entrypoint non-invocable while
    # publishing the explicitly qualified Codex adapter as its own skill.
    for name, config in support.items():
        if not config.get('entrypoint'):
            continue
        if config.get('status') != 'support-only' or not re.fullmatch(r'[a-z0-9-]+', name):
            sys.exit(f'Invalid Codex support entrypoint configuration for {name}')
        source = config.get('body')
        if not source:
            sys.exit(f'Missing Codex support entrypoint body for {name}')
        body_path = contained(root, source)
        body = open(body_path, encoding='utf-8').read().strip()
        source_skill = os.path.join(root, 'skills', name, 'SKILL.md')
        source_fm, source_body = split_md(source_skill)
        desc = config.get('description', source_fm.get('description', '')).strip()
        if not desc:
            sys.exit(f'Missing Codex support entrypoint description for {name}')
        category = config.get('category', 'other')
        dest = os.path.join(out, '.agents', 'skills', name)
        copy_resources(os.path.dirname(source_skill), dest)
        for destination, resource in config.get('resources', {}).items():
            source_path = contained(root, resource)
            target_path = contained(dest, destination)
            if not dry:
                os.makedirs(os.path.dirname(target_path), exist_ok=True)
                shutil.copy2(source_path, target_path)
        write(os.path.join(dest, 'references', 'arth-source.md'), source_body + '\n')
        write(os.path.join(dest, 'references', 'codex-runtime.md'), runtime)
        body = ("Before executing, if `.claude/extensions/.enabled.json` exists, run "
                "`bash .agents/skills/_lib/extensions-context.sh " + name + "` from the "
                "project root. Read the applicable rules and shared waivers it returns, "
                "and apply them to this workflow and delegated tasks. Read full referenced "
                "rule files when the summary is truncated. Enabling a pack is not proof "
                "that its rules passed; retain actual review evidence.\n\n" + body)
        write(os.path.join(dest, 'SKILL.md'),
              f"---\nname: {json.dumps(name)}\ndescription: {json.dumps(desc)}\n---\n\n{body}\n")
        write(os.path.join(dest, 'agents', 'openai.yaml'),
              "policy:\n  allow_implicit_invocation: false\n")
        audit.append({"type": "codex-skill", "source": source, "name": name,
                      "status": "adapted", "description": desc, "category": category,
                      "requires": config.get('requires', []),
                      "verification": config.get('verification', 'Adapter configuration validated; runtime behavior requires qualification.')})
        n += 1
    copy_resources(os.path.join(root, "extensions"), os.path.join(out, ".agents", "skills", "_lib", "extensions"))
    write(os.path.join(out, "codex-parity.json"), json.dumps({
        "schema_version": 1,
        "harness": "codex-cli",
        "scope": "portable.manifest; static migration signals, not runtime validation",
        "skills_packaged": n,
        "features": audit,
    }, indent=2) + '\n')
print(n)
PY
)
    if [ "$DRY" = 1 ]; then
        echo "[$h] would compile $count skills → $OUT"
    else
        echo "[$h] compiled $count skills → $OUT"
    fi
done
