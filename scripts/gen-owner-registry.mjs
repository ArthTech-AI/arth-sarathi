#!/usr/bin/env node
// scripts/gen-owner-registry.mjs
//
// Generates owner-registry.json at the repo root by merging two sources:
//   1. portable.manifest  — agent/skill/skill-dir entries -> owner "TK" (toolkit)
//   2. .claude/registry.json — entries with source=="project" -> owner "UC" (user/project custom)
//
// Entry shape: { name, type, owner, namespace, source }
//   name      — bare skill/agent name (filename stem for agent/skill, dirname for skill-dir)
//   type      — "agent" | "skill"
//   owner     — "TK" (portable) | "UC" (project-custom)
//   namespace — reserved for future plugin namespacing; always "" today
//   source    — "portable.manifest" | "registry.json"
//
// Idempotence (SC-10): if owner-registry.json already exists and its source_hash
// matches the freshly-computed hash, the file is NOT rewritten.
// Only when the hash differs: bump registry_version (existing+1, or 1 if new).
//
// Usage:
//   node scripts/gen-owner-registry.mjs
//
// npm scripts (if package.json has a "scripts" block):
//   gen:owner-registry  -> node scripts/gen-owner-registry.mjs

import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, existsSync, readdirSync, statSync } from 'node:fs';
import { resolve, dirname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..');

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function sha256(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

function readFileSafe(absPath) {
  try {
    return readFileSync(absPath, 'utf8');
  } catch (e) {
    throw new Error(`Failed to read ${absPath}: ${e.message}`);
  }
}

// For OPTIONAL sources (e.g. .claude/registry.json, a gitignored runtime artifact
// that is absent in a fresh checkout / CI). Returns '' when the file does not exist
// so the generator degrades to TK-only output instead of crashing. Other read errors
// (permissions, etc.) still throw.
function readFileOptional(absPath) {
  try {
    return readFileSync(absPath, 'utf8');
  } catch (e) {
    if (e.code === 'ENOENT') return '';
    throw new Error(`Failed to read ${absPath}: ${e.message}`);
  }
}

// ---------------------------------------------------------------------------
// Source 1: portable.manifest
// Parse TYPE PATH lines. Only agent / skill / skill-dir contribute entries.
// Type mapping:
//   agent     -> type="agent", name=filename stem (strip .md)
//   skill     -> type="skill", name=filename stem (strip .md)
//   skill-dir -> type="skill", name=dirname (last path component)
// All -> owner="TK"
// ---------------------------------------------------------------------------

function parseManifest(manifestPath) {
  const text = readFileSafe(manifestPath);
  const entries = [];

  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;

    const parts = line.split(/\s+/);
    if (parts.length < 2) continue;

    const [manifestType, pathStr] = parts;
    if (!['agent', 'skill', 'skill-dir'].includes(manifestType)) continue;

    const lastSegment = pathStr.split('/').pop() ?? '';
    let name;
    let type;

    if (manifestType === 'agent') {
      // e.g. agents/architect.md -> name="architect", type="agent"
      name = lastSegment.replace(/\.md$/, '');
      type = 'agent';
    } else if (manifestType === 'skill') {
      // e.g. skills/explore.md -> name="explore", type="skill"
      name = lastSegment.replace(/\.md$/, '');
      type = 'skill';
    } else {
      // skill-dir: e.g. skills/autopilot -> name="autopilot", type="skill"
      name = lastSegment;
      type = 'skill';
    }

    if (!name) continue;

    entries.push({
      name,
      type,
      owner: 'TK',
      namespace: '',
      source: 'portable.manifest',
    });
  }

  return entries;
}

// ---------------------------------------------------------------------------
// Source 2: .claude/registry.json
// Include entries where source == "project" -> owner="UC".
// Skip source == "portable" (those are already covered by portable.manifest as TK).
// ---------------------------------------------------------------------------

function parseRegistry(registryPath) {
  const text = readFileOptional(registryPath);
  // Optional source: absent (gitignored) or empty -> no UC entries (TK-only output).
  if (!text.trim()) return [];
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (e) {
    throw new Error(`Failed to parse ${registryPath}: ${e.message}`);
  }

  const entries = [];
  for (const entry of (parsed.entries ?? [])) {
    if (entry.source !== 'project') continue;

    const type = entry.type === 'agent' ? 'agent' : 'skill';
    entries.push({
      name: entry.name,
      type,
      owner: 'UC',
      namespace: '',
      source: 'registry.json',
    });
  }

  return entries;
}

// ---------------------------------------------------------------------------
// Source 3: vendored third-party skill libraries
// Skill directories the toolkit REDISTRIBUTES but does not author. These are
// third-party by provenance (e.g. the open-source "superpowers" framework by
// obra/Jesse Vincent), so they classify as owner="3P", NOT "TK".
//
// They are deliberately NOT in portable.manifest (which would mark them TK and
// over-credit the toolkit with someone else's skills) and they are not MCP tools
// (the only other 3P path in the classifier), so without this source they fall
// through every owner-resolution tier to '?' — which is the exact bug that made
// every superpowers-driven cost turn collapse to DC/Unattributed.
//
// Scan each dir's immediate subdirectories (one skill per subdir) -> 3P entries.
// ---------------------------------------------------------------------------

const VENDORED_3P_DIRS = [
  { dir: 'skills/superpowers', source: 'vendored:superpowers' },
];

function parseVendoredThirdParty(repoRoot) {
  const entries = [];
  for (const { dir, source } of VENDORED_3P_DIRS) {
    const absDir = resolve(repoRoot, dir);
    if (!existsSync(absDir)) continue;
    let names;
    try {
      names = readdirSync(absDir).filter((n) => {
        try {
          return statSync(resolve(absDir, n)).isDirectory();
        } catch (_) {
          return false;
        }
      });
    } catch (_) {
      continue;
    }
    for (const name of names.sort()) {
      entries.push({ name, type: 'skill', owner: '3P', namespace: '', source });
    }
  }
  return entries;
}

// ---------------------------------------------------------------------------
// Merge + deduplicate
// Precedence on (type, name) collision: UC (project) > 3P (vendored) > TK (portable).
// UC wins per the DA#8 invariant — a project override beats the portable default,
// matching the live hook's owner resolution. 3P (vendored third-party) shadows TK
// so a name that is both manifest-listed and vendored resolves to its true 3P
// provenance rather than over-crediting the toolkit. Collisions are unlikely in
// practice (superpowers names don't overlap the manifest) but the order is explicit.
// Sort deterministically by (type, name).
// ---------------------------------------------------------------------------

function mergeEntries(tkEntries, tpEntries, ucEntries) {
  const map = new Map();

  // Index key: "type:name"
  const key = (e) => `${e.type}:${e.name}`;

  for (const e of tkEntries) {
    map.set(key(e), e);
  }
  // 3P (vendored third-party) shadows TK on collision.
  for (const e of tpEntries) {
    map.set(key(e), e);
  }
  // DA#8 invariant: a project (UC) entry SHADOWS a portable (TK) entry of the
  // same (type, name) — UC wins on collision. This must match the live hook's
  // owner resolution (otel-telemetry.sh: project_match wins over portable_match),
  // otherwise the span's primitive.owner and owner-registry.json would diverge.
  for (const e of ucEntries) {
    map.set(key(e), e);
  }

  return [...map.values()].sort((a, b) => {
    if (a.type !== b.type) return a.type < b.type ? -1 : 1;
    return a.name < b.name ? -1 : 1;
  });
}

// ---------------------------------------------------------------------------
// Compute source hash
// Hash is over the raw bytes of the two source files plus the vendored-3P key,
// in deterministic order (manifest, registry, vendored), so any change in any of
// the three sources invalidates it.
// ---------------------------------------------------------------------------

function computeSourceHash(manifestText, registryText, vendoredKey) {
  return sha256(manifestText + '\x00' + registryText + '\x00' + (vendoredKey ?? ''));
}

// ---------------------------------------------------------------------------
// Main
// ---------------------------------------------------------------------------

const MANIFEST_PATH = resolve(REPO_ROOT, 'portable.manifest');
const REGISTRY_PATH = resolve(REPO_ROOT, '.claude', 'registry.json');
const OUTPUT_PATH = resolve(REPO_ROOT, 'owner-registry.json');

const manifestText = readFileSafe(MANIFEST_PATH);
const registryText = readFileOptional(REGISTRY_PATH);

// Vendored third-party (3P) scan — part of the source hash so adding/removing a
// vendored skill dir (e.g. a superpowers skill) invalidates the cache.
const tpEntries = parseVendoredThirdParty(REPO_ROOT);
const vendoredKey = tpEntries.map((e) => `${e.source}/${e.name}`).sort().join(',');

const sourceHash = computeSourceHash(manifestText, registryText, vendoredKey);

// Idempotence check: if output exists and hash matches, skip rewrite
if (existsSync(OUTPUT_PATH)) {
  let existing;
  try {
    existing = JSON.parse(readFileSync(OUTPUT_PATH, 'utf8'));
  } catch (_) {
    existing = null;
  }

  if (existing && existing.source_hash === sourceHash) {
    console.log(`[gen-owner-registry] source_hash unchanged — skipping rewrite (registry_version=${existing.registry_version})`);
    process.exit(0);
  }
}

// Parse all three sources (tpEntries computed above for the hash)
const tkEntries = parseManifest(MANIFEST_PATH);
const ucEntries = parseRegistry(REGISTRY_PATH);
const entries = mergeEntries(tkEntries, tpEntries, ucEntries);

// Determine registry_version
let registryVersion = 1;
if (existsSync(OUTPUT_PATH)) {
  try {
    const old = JSON.parse(readFileSync(OUTPUT_PATH, 'utf8'));
    if (typeof old.registry_version === 'number' && old.registry_version > 0) {
      registryVersion = old.registry_version + 1;
    }
  } catch (_) {
    // Corrupt file — start at 1
  }
}

const output = {
  registry_version: registryVersion,
  generated: new Date().toISOString(),
  source_hash: sourceHash,
  entries,
};

writeFileSync(OUTPUT_PATH, JSON.stringify(output, null, 2) + '\n', 'utf8');
console.log(`[gen-owner-registry] wrote owner-registry.json — registry_version=${registryVersion}, entries=${entries.length}, source_hash=${sourceHash.slice(0, 12)}...`);
