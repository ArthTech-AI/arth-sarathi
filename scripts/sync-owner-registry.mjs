#!/usr/bin/env node
// scripts/sync-owner-registry.mjs
//
// Copies owner-registry.json (generated at repo root) into the Arth monorepo
// vendored path: ../arth/packages/shared/src/owner-registry.generated.json
//
// Also writes a companion timestamp file:
//   ../arth/packages/shared/src/owner-registry-synced-at.json
// with shape: { synced_at: "<ISO timestamp>", source_hash: "<hash>" }
//
// IMPORTANT: This script MUST EXIST and be syntactically valid.
//            DO NOT run it against ../arth in the current PR — the vendored
//            file lands in the arth PR separately. Verify syntax only:
//              node --check scripts/sync-owner-registry.mjs
//
// Usage (after running gen:owner-registry):
//   node scripts/sync-owner-registry.mjs
//
// npm scripts (if package.json has a "scripts" block):
//   sync:owner-registry  -> node scripts/sync-owner-registry.mjs

import { readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, '..');

// Source: generated artifact at repo root
const SOURCE_PATH = resolve(REPO_ROOT, 'owner-registry.json');

// Destination: vendored path inside arth monorepo (sibling repo)
const ARTH_SHARED_SRC = resolve(REPO_ROOT, '..', 'arth', 'packages', 'shared', 'src');
const DEST_REGISTRY = resolve(ARTH_SHARED_SRC, 'owner-registry.generated.json');
const DEST_TIMESTAMP = resolve(ARTH_SHARED_SRC, 'owner-registry-synced-at.json');

// ---------------------------------------------------------------------------
// Validate source exists
// ---------------------------------------------------------------------------

if (!existsSync(SOURCE_PATH)) {
  console.error(`[sync-owner-registry] ERROR: source not found: ${SOURCE_PATH}`);
  console.error(`  Run "node scripts/gen-owner-registry.mjs" first.`);
  process.exit(1);
}

// ---------------------------------------------------------------------------
// Read source
// ---------------------------------------------------------------------------

let source;
try {
  source = JSON.parse(readFileSync(SOURCE_PATH, 'utf8'));
} catch (e) {
  console.error(`[sync-owner-registry] ERROR: failed to parse ${SOURCE_PATH}: ${e.message}`);
  process.exit(1);
}

// ---------------------------------------------------------------------------
// Ensure destination directory exists
// ---------------------------------------------------------------------------

if (!existsSync(ARTH_SHARED_SRC)) {
  console.error(`[sync-owner-registry] ERROR: destination directory does not exist: ${ARTH_SHARED_SRC}`);
  console.error(`  Ensure ../arth repo is checked out and packages/shared/src exists.`);
  process.exit(1);
}

// ---------------------------------------------------------------------------
// Copy registry file
// ---------------------------------------------------------------------------

writeFileSync(DEST_REGISTRY, JSON.stringify(source, null, 2) + '\n', 'utf8');

// ---------------------------------------------------------------------------
// Write companion timestamp
// ---------------------------------------------------------------------------

const timestamp = {
  synced_at: new Date().toISOString(),
  source_hash: source.source_hash ?? '',
  registry_version: source.registry_version ?? 0,
};

writeFileSync(DEST_TIMESTAMP, JSON.stringify(timestamp, null, 2) + '\n', 'utf8');

console.log(`[sync-owner-registry] synced owner-registry.json -> ${DEST_REGISTRY}`);
console.log(`[sync-owner-registry] wrote timestamp           -> ${DEST_TIMESTAMP}`);
console.log(`[sync-owner-registry] registry_version=${source.registry_version}, entries=${(source.entries ?? []).length}`);
