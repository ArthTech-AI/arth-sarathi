'use strict';

const fs = require('fs');
const path = require('path');

function parseArgs(args) {
  const values = { both: false, claudeCategories: null, includePreview: false, codexHooks: false, json: false, target: '.' };
  const positional = [];
  for (let i = 0; i < args.length; i += 1) {
    const arg = args[i];
    if (arg === '--both') values.both = true;
    else if (arg === '--json') values.json = true;
    else if (arg === '--include-preview') values.includePreview = true;
    else if (arg === '--codex-hooks') values.codexHooks = true;
    else if (arg === '--claude-categories') {
      if (!args[i + 1] || args[i + 1].startsWith('--')) throw new Error('--claude-categories requires a comma-separated list');
      values.claudeCategories = args[++i];
    } else if (arg.startsWith('--')) throw new Error(`Unknown setup option: ${arg}`);
    else positional.push(arg);
  }
  if (!values.both) throw new Error('Usage: arthai setup --both --claude-categories LIST [project-path] [--include-preview] [--codex-hooks] [--json]');
  if (!values.claudeCategories || positional.length > 1) {
    throw new Error('Usage: arthai setup --both --claude-categories LIST [project-path] [--include-preview] [--codex-hooks] [--json]');
  }
  const categories = [...new Set(values.claudeCategories.split(',').map(x => x.trim()).filter(Boolean))];
  if (!categories.length || categories.some(x => !/^[a-z][a-z0-9_-]*$/.test(x))) {
    throw new Error('Claude categories must be comma-separated category names');
  }
  values.claudeCategories = categories.join(',');
  values.target = path.resolve(positional[0] || '.');
  return values;
}

function setupBoth({ toolkitDir, target, claudeCategories, includePreview = false, codexHooks = false,
  spawn, installCodex, setupCodexHooks }) {
  const categories = [...new Set(String(claudeCategories || '').split(',').map(x => x.trim()).filter(Boolean))];
  if (!categories.length || categories.some(x => !/^[a-z][a-z0-9_-]*$/.test(x))) {
    throw new Error('Claude categories must be comma-separated category names');
  }
  const project = fs.realpathSync(target);
  if (!fs.statSync(project).isDirectory()) throw new Error('Project path must be a directory');
  const installScript = path.join(toolkitDir, 'install.sh');
  if (!fs.statSync(installScript).isFile()) throw new Error('Claude installer is missing from the Arth toolkit package');
  if (typeof spawn !== 'function' || typeof installCodex !== 'function') {
    throw new Error('Both host installers are required');
  }

  const results = {};
  try {
    const claude = spawn('bash', [installScript, '--categories', categories.join(','), project],
      { stdio: 'inherit' });
    results.claude = { status: !claude?.error && claude?.status === 0 ? 'installed' : 'failed' };
    if (claude?.error) results.claude.reason = 'Claude installer could not start';
    else if (claude?.status !== 0) results.claude.exit_code = claude?.status ?? null;
  } catch (error) {
    results.claude = { status: 'failed', reason: error.message };
  }

  try {
    const report = installCodex(toolkitDir, project, { includePreview, categories });
    results.codex = { status: report.installed === false ? 'incomplete' : 'installed', skills: report.skills?.length || 0,
      agents: report.agents?.length || 0,
      ...(report.unsupportedCategories?.length ? { unsupported_categories: report.unsupportedCategories } : {}),
      ...(report.previewOnlyCategories?.length ? { preview_only_categories: report.previewOnlyCategories } : {}),
      ...(report.unsupportedFeatures?.length ? { unsupported_features: report.unsupportedFeatures } : {}) };
  } catch (error) {
    results.codex = { status: 'failed', reason: error.message };
  }
  if (codexHooks) {
    if (typeof setupCodexHooks !== 'function') {
      results.codex_hooks = { status: 'failed', reason: 'Codex hook installer is unavailable' };
    } else {
      try {
        const hookReport = setupCodexHooks(project);
        results.codex_hooks = { status: 'review-required', ...hookReport,
          next: 'Review and trust the exact installed definitions through Codex /hooks; Arth does not activate hook trust.' };
      } catch (error) {
        results.codex_hooks = { status: 'failed', reason: error.message };
      }
    }
  }
  const unsupported = results.codex.unsupported_categories || [];
  const previewOnly = results.codex.preview_only_categories || [];
  const unsupportedFeatures = results.codex.unsupported_features || [];
  return { action: 'setup-both', project, hosts: results,
    ok: results.claude.status === 'installed' && results.codex.status === 'installed' &&
      (!codexHooks || results.codex_hooks.status === 'review-required') &&
      unsupported.length === 0 && previewOnly.length === 0 && unsupportedFeatures.length === 0,
    ...(unsupported.length ? { unsupported_categories: unsupported } : {}),
    ...(previewOnly.length ? { preview_only_categories: previewOnly } : {}),
    ...(unsupportedFeatures.length ? { unsupported_features: unsupportedFeatures } : {}),
    note: codexHooks
      ? 'Codex hook definitions are configured but remain inactive until reviewed and trusted in Codex; shared project knowledge is not duplicated.'
      : 'Each host keeps its native skills, agents, configuration and hooks; shared project knowledge is not duplicated.' };
}

module.exports = { parseArgs, setupBoth };
