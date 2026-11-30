'use strict';

// Project-scoped Codex skills and agents. No user config or AGENTS.md edits.
const fs = require('fs');
const path = require('path');
const os = require('os');
const { createHash } = require('crypto');
const { spawnSync } = require('child_process');

const STATE = '.agents/arth-codex-install.json';
const HASH = /^[a-f0-9]{64}$/;

function parseArgs(args) {
  const action = args[0];
  if (!['install', 'update', 'doctor', 'uninstall', 'context'].includes(action)) {
    throw new Error('Usage: arthai codex install|update|doctor|uninstall|context [project-path] [--json] [--include-preview]');
  }
  const rest = args.slice(1);
  const positional = rest.filter(x => !x.startsWith('--'));
  if (positional.length > 1 || rest.some(x => x.startsWith('--') && !['--json', '--include-preview'].includes(x))) {
    throw new Error('Expected one project path and optional --json/--include-preview.');
  }
  if (rest.includes('--include-preview') && !['install', 'update'].includes(action)) throw new Error('--include-preview requires install or update.');
  return { action, target: path.resolve(positional[0] || '.'), json: rest.includes('--json'), includePreview: rest.includes('--include-preview') ? true : undefined };
}

function targetRoot(target) {
  if (!fs.statSync(target).isDirectory()) throw new Error('Project path must be a directory.');
  return fs.realpathSync(target);
}

function stat(file) {
  try { return fs.lstatSync(file); } catch (error) {
    if (error.code === 'ENOENT') return null;
    throw error;
  }
}

function safePath(root, relative) {
  if (relative !== STATE && !/^\.agents\/skills\/(?:[a-z0-9-]+|_lib)\/.+/.test(relative) &&
      !/^\.codex\/agents\/[a-z0-9-]+\.toml$/.test(relative)) {
    throw new Error(`Invalid managed path: ${relative}`);
  }
  const parts = relative.split('/');
  if (parts.some(p => !p || p === '.' || p === '..' || p.includes('\\'))) {
    throw new Error(`Invalid managed path: ${relative}`);
  }
  let current = root;
  for (const part of parts) {
    current = path.join(current, part);
    const info = stat(current);
    if (info?.isSymbolicLink()) throw new Error(`Refusing symlink: ${current}`);
  }
  return current;
}

function fingerprint(file) {
  const info = stat(file);
  if (!info) return null;
  if (!info.isFile()) throw new Error(`Expected regular file: ${file}`);
  return { sha256: createHash('sha256').update(fs.readFileSync(file)).digest('hex'), mode: info.mode & 0o777 };
}

function matches(a, b) {
  return a && b && a.sha256 === b.sha256 && a.mode === b.mode;
}

function readState(root) {
  const file = safePath(root, STATE);
  if (!stat(file)) return null;
  const data = JSON.parse(fs.readFileSync(file, 'utf8'));
  if (data.schema_version !== 1 || !data.files || typeof data.files !== 'object' || Array.isArray(data.files)) {
    throw new Error('Invalid Arth Codex ownership manifest.');
  }
  for (const [relative, entry] of Object.entries(data.files)) {
    if (relative === STATE || !entry || !HASH.test(entry.sha256) ||
        !Number.isInteger(entry.mode) || entry.mode < 0 || entry.mode > 0o777) {
      throw new Error(`Invalid ownership record: ${relative}`);
    }
    safePath(root, relative);
  }
  return data;
}

function writeState(root, data) {
  const file = safePath(root, STATE);
  fs.mkdirSync(path.dirname(file), { recursive: true });
  // Exclusive temporary file prevents accidental replacement through a stale link.
  const dir = fs.mkdtempSync(path.join(path.dirname(file), '.arth-codex-'));
  try {
    const temporary = path.join(dir, 'state.json');
    fs.writeFileSync(temporary, JSON.stringify(data, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
    fs.renameSync(temporary, file);
  } finally { fs.rmdirSync(dir); }
}

function walk(dir) {
  const files = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const file = path.join(dir, entry.name);
    if (entry.isSymbolicLink()) throw new Error(`Refusing build symlink: ${file}`);
    if (entry.isDirectory()) files.push(...walk(file));
    else if (entry.isFile()) files.push(file);
    else throw new Error(`Unsupported build file: ${file}`);
  }
  return files.sort();
}

function prune(root, relative) {
  let dir = path.dirname(safePath(root, relative));
  const stop = path.join(root, relative.split('/')[0]);
  while (dir !== stop) {
    try { fs.rmdirSync(dir); } catch (error) {
      if (['ENOTEMPTY', 'ENOENT', 'EEXIST'].includes(error.code)) return;
      throw error;
    }
    dir = path.dirname(dir);
  }
}

function installBuild(build, target, { update = false, includePreview, categories } = {}) {
  const root = targetRoot(target);
  const previous = readState(root);
  includePreview = includePreview ?? previous?.include_preview ?? false;
  categories = categories ?? previous?.categories ?? null;
  if (categories && (!Array.isArray(categories) || categories.some(x => typeof x !== 'string' || !/^[a-z][a-z0-9_-]*$/.test(x)))) {
    throw new Error('Codex categories must be an array of category names.');
  }
  const categorySet = categories ? new Set(categories) : null;
  if (update && !previous) throw new Error('Arth Codex is not installed; run arthai codex install first.');
  const report = JSON.parse(fs.readFileSync(path.join(build, 'codex-parity.json'), 'utf8'));
  if (report.schema_version !== 1 || report.harness !== 'codex-cli' || !Array.isArray(report.features)) {
    throw new Error('Invalid Codex build report.');
  }
  const inCategory = feature => !categorySet || categorySet.has(feature.category);
  const selected = report.features.filter(f => inCategory(f) && (f.status === 'adapted' ||
    (includePreview && ['compatibility-adapted', 'adapted-preview'].includes(f.status))));
  const agents = report.features.filter(f => inCategory(f) && f.type === 'agent' && f.status === 'native-agent');
  const categoryCoverage = categorySet ? {
    unsupportedCategories: [...categorySet].filter(category => !report.features.some(f => f.category === category &&
      ['adapted', 'native-agent', ...(includePreview ? ['compatibility-adapted', 'adapted-preview'] : [])].includes(f.status))),
    previewOnlyCategories: includePreview ? [] : [...categorySet].filter(category => !report.features.some(f => f.category === category &&
      ['adapted', 'native-agent'].includes(f.status)) && report.features.some(f => f.category === category &&
      ['compatibility-adapted', 'adapted-preview'].includes(f.status))),
    unsupportedFeatures: report.features.filter(f => categorySet.has(f.category) && f.type === 'hook' &&
      f.status === 'not-exported').map(f => f.source).sort()
  } : { unsupportedCategories: [], previewOnlyCategories: [], unsupportedFeatures: [] };
  if (!selected.length && !agents.length) {
    return { action: update ? 'update' : 'install', project: root, skills: [], agents: [], installed: false,
      ...(categories ? { categories } : {}), ...categoryCoverage, include_preview: includePreview,
      files: 0, scope: 'No Codex skill or native agent matches the selected categories.' };
  }
  const desired = {};
  const sources = {};
  for (const skill of selected) {
    if (!/^[a-z0-9-]+$/.test(skill.name)) throw new Error('Invalid skill name in build report.');
    const prefix = `.agents/skills/${skill.name}/`;
    const sourceDir = path.join(build, prefix);
    safePath(build, prefix + 'SKILL.md');
    if (!stat(path.join(sourceDir, 'SKILL.md'))?.isFile()) throw new Error(`Missing entry point: ${skill.name}`);
    const destination = safePath(root, prefix + 'SKILL.md');
    const owned = Object.keys(previous?.files || {}).some(p => p.startsWith(prefix));
    if (!owned && stat(path.dirname(destination))) {
      throw new Error(`Existing unowned skill directory: ${path.dirname(destination)}`);
    }
    for (const source of walk(sourceDir)) {
      const relative = path.relative(build, source).split(path.sep).join('/');
      safePath(root, relative);
      desired[relative] = fingerprint(source);
      sources[relative] = source;
    }
  }

  // Agents inherit execution policy; their files are owned individually, so authored
  // roles beside them remain untouched. Shared procedural resources have no entrypoint.
  for (const agent of agents) {
    if (!/^[a-z0-9-]+$/.test(agent.name)) throw new Error('Invalid agent name in build report.');
    const relative = `.codex/agents/${agent.name}.toml`;
    const source = safePath(build, relative);
    if (!stat(source)?.isFile()) throw new Error(`Missing agent: ${agent.name}`);
    desired[relative] = fingerprint(source);
    sources[relative] = source;
  }
  const supportDirs = new Set(['_lib', ...report.features
    .filter(f => inCategory(f) && f.type === 'skill-dir' && f.status === 'support-only')
    .map(f => path.basename(f.source))]);
  for (const name of supportDirs) {
    if (!/^(?:[a-z0-9-]+|_lib)$/.test(name)) throw new Error('Invalid support resource name');
    const prefix = `.agents/skills/${name}/`;
    const library = safePath(build, prefix + 'resource');
    if (!stat(path.dirname(library))) continue;
    const destination = path.dirname(safePath(root, prefix + 'resource'));
    const owned = Object.keys(previous?.files || {}).some(p => p.startsWith(prefix));
    if (!owned && stat(destination)) throw new Error(`Existing unowned shared resource directory: ${destination}`);
    for (const source of walk(path.dirname(library))) {
      const relative = path.relative(build, source).split(path.sep).join('/');
      safePath(root, relative);
      desired[relative] = fingerprint(source);
      sources[relative] = source;
    }
  }

  // Validate ALL conflicts before changing any project file, including stale files.
  for (const relative of new Set([...Object.keys(previous?.files || {}), ...Object.keys(desired)])) {
    const current = fingerprint(safePath(root, relative));
    const old = previous?.files[relative];
    if (current && (!old || !matches(current, old))) {
      throw new Error(`Local file preserved; resolve conflict before updating: ${relative}`);
    }
  }
  const state = { schema_version: 1, include_preview: includePreview, ...(categories ? { categories } : {}), agents: agents.map(a => ({ name: a.name, status: a.status, category: a.category || 'other', verification: a.verification })), skills: selected.map(f => ({ name: f.name, status: f.status, category: f.category || 'other', description: f.description || '',
    requires: f.requires || [], verification: f.verification || 'Not live-verified' })), files: desired };

  // Roll back a failed write; ownership must never describe a partial installation.
  const before = new Map();
  try {
    for (const relative of new Set([...Object.keys(previous?.files || {}), ...Object.keys(desired)])) {
      const file = safePath(root, relative);
      const current = fingerprint(file);
      before.set(relative, current ? { bytes: fs.readFileSync(file), mode: current.mode } : null);
      if (desired[relative]) {
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.copyFileSync(sources[relative], file);
        fs.chmodSync(file, desired[relative].mode);
      } else if (current) fs.unlinkSync(file);
    }
    writeState(root, state);
  } catch (error) {
    for (const [relative, saved] of before) {
      const file = safePath(root, relative);
      if (saved) {
        fs.writeFileSync(file, saved.bytes);
        fs.chmodSync(file, saved.mode);
      } else if (stat(file)) fs.unlinkSync(file);
    }
    for (const relative of before.keys()) prune(root, relative);
    throw error;
  }
  for (const relative of Object.keys(previous?.files || {})) if (!desired[relative]) prune(root, relative);
  return { action: update ? 'update' : 'install', project: root, skills: state.skills,
    agents: state.agents, ...(categories ? { categories } : {}), ...categoryCoverage,
    include_preview: includePreview, files: Object.keys(desired).length, scope: 'skills and native agents; hooks and MCP configured separately' };
}

function install(toolkit, target, options) {
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'arth-codex-build-'));
  try {
    const result = spawnSync('bash', [path.join(toolkit, 'scripts/compile-harness.sh'),
      '--harness', 'codex', '--out', temporary], { encoding: 'utf8', timeout: 30000 });
    if (result.error || result.status !== 0) throw new Error(`Codex build failed: ${result.error?.message || result.stderr}`);
    return installBuild(path.join(temporary, 'codex'), target, options);
  } finally { fs.rmSync(temporary, { recursive: true, force: true }); }
}

function uninstall(target) {
  const root = targetRoot(target);
  const state = readState(root);
  if (!state) return { action: 'uninstall', removed: [], preserved: [], installed: false };
  const removed = [], preserved = [];
  // Preflight every path before deleting anything.
  const current = Object.fromEntries(Object.keys(state.files).map(p => [p, fingerprint(safePath(root, p))]));
  const group = relative => relative.startsWith('.codex/agents/') ? relative : relative.split('/').slice(0, 3).join('/');
  const blocked = new Set(Object.entries(state.files)
    .filter(([relative, expected]) => current[relative] && !matches(current[relative], expected))
    .map(([relative]) => group(relative)));
  // An edited workflow still needs its scripts, shared procedures and specialists.
  if (blocked.size) {
    const entrypointGroups = new Set((state.skills || []).map(skill => `.agents/skills/${skill.name}`));
    for (const relative of Object.keys(state.files)) {
      if (relative.startsWith('.agents/skills/') && !entrypointGroups.has(group(relative))) blocked.add(group(relative));
    }
  }
  if ([...blocked].some(p => p.startsWith('.agents/skills/') && p !== '.agents/skills/_lib')) {
    for (const relative of Object.keys(state.files)) if (relative.startsWith('.codex/agents/')) blocked.add(relative);
  }
  for (const [relative, expected] of Object.entries(state.files)) {
    if (current[relative] && blocked.has(group(relative))) {
      preserved.push(relative);
    } else {
      if (current[relative]) fs.unlinkSync(safePath(root, relative));
      removed.push(relative);
      delete state.files[relative];
    }
  }
  state.skills = (state.skills || []).filter(skill => state.files[`.agents/skills/${skill.name}/SKILL.md`]);
  state.agents = (state.agents || []).filter(agent => state.files[`.codex/agents/${agent.name}.toml`]);
  if (preserved.length) writeState(root, state);
  else fs.unlinkSync(safePath(root, STATE));
  for (const relative of removed) prune(root, relative);
  return { action: 'uninstall', removed, preserved, installed: preserved.length > 0 };
}

function doctor(target, run = spawnSync) {
  const root = targetRoot(target);
  const state = readState(root);
  const check = (command, args) => {
    const result = run(command, args, { encoding: 'utf8', timeout: 5000 });
    return { ok: !result.error && result.status === 0, output: result.stdout || '' };
  };
  const version = check('codex', ['--version']);
  const help = version.ok ? check('codex', ['exec', '--help']) : { ok: false, output: '' };
  const capabilities = { exec: help.ok, json: help.output.includes('--json'), sandbox: help.output.includes('--sandbox') };
  const gh = check('gh', ['--version']);
  const dependencies = { gh: gh.ok };
  for (const skill of state?.skills || []) {
    for (const name of skill.requires || []) {
      if (name in dependencies) continue;
      // Ownership metadata is project data, not authority to execute arbitrary commands.
      dependencies[name] = name === 'python3'
        ? check(name, ['-c', 'import sys; sys.exit(sys.version_info < (3, 9))']).ok
        : name === 'git' ? check(name, ['--version']).ok
          : name === 'xcodebuild' ? check(name, ['-version']).ok
            : name === 'xcrun' ? check(name, ['--version']).ok : false;
    }
  }
  const files = Object.entries(state?.files || {}).map(([relative, expected]) => {
    const current = fingerprint(safePath(root, relative));
    return { path: relative, status: !current ? 'missing' : matches(current, expected) ? 'ok' : 'modified' };
  });
  return { action: 'doctor', project: root, installed: Boolean(state),
    ok: Boolean(state) && files.length > 0 && files.every(f => f.status === 'ok') &&
      version.ok && Object.values(capabilities).every(Boolean) && Object.values(dependencies).every(Boolean),
    codex: { available: version.ok, version: version.output.trim(), capabilities },
    github: { cli: gh.ok, authentication: 'not-checked' },
    dependencies, skills: state?.skills || [], agents: state?.agents || [], include_preview: state?.include_preview || false, files, scope: 'skills and native agents; hooks and MCP configured separately' };
}

function context(toolkit, target) {
  const result = spawnSync('python3', [path.join(toolkit, 'skills/_lib/runtime-context.py'), target],
    { encoding: 'utf8', timeout: 12000 });
  if (result.error || result.status !== 0) throw new Error(result.error?.message || result.stderr.trim());
  return JSON.parse(result.stdout);
}

module.exports = { parseArgs, install, installBuild, uninstall, doctor, context };
