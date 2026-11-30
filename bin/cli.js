#!/usr/bin/env node
// bin/cli.js — npx @arthai/agents CLI
// Thin wrapper: parses args, installs compiled plugins or shells out to install.sh

'use strict';

const { execSync, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');

const TOOLKIT_DIR = path.resolve(__dirname, '..');
const BUNDLES_DIR = path.join(TOOLKIT_DIR, 'bundles');
const PLUGINS_DIR = path.join(TOOLKIT_DIR, 'dist', 'plugins');
const INSTALL_SH = path.join(TOOLKIT_DIR, 'install.sh');

const WORKER_URL = 'https://license-worker.muddassar-shaikh.workers.dev';
const KEY_PATTERN = /^ARTH-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$/;
const ARTHAI_DIR = path.join(process.env.HOME || '~', '.arthai');
const LICENSE_FILE_ARTHAI = path.join(ARTHAI_DIR, 'license');
const VALIDATION_CACHE_FILE = path.join(ARTHAI_DIR, 'validation-cache');
const MANAGED_BLOCK_START = '<!-- >>> claude-agents toolkit (DO NOT EDIT THIS BLOCK) >>> -->';
const MANAGED_BLOCK_END   = '<!-- <<< claude-agents toolkit <<< -->';
const GITIGNORE_BLOCK_START = '# >>> claude-agents managed (DO NOT EDIT THIS BLOCK) >>>';
const GITIGNORE_BLOCK_END   = '# <<< claude-agents managed <<<';

const args = process.argv.slice(2);
const command = args[0];

switch (command) {
  case 'codex':
    handleCodex(args.slice(1));
    break;
  case 'setup':
    handleSetupBoth(args.slice(1));
    break;
  case 'project-artifacts':
    handleProjectArtifacts(args.slice(1));
    break;
  case 'activate':
    handleActivate(args[1]);
    break;
  case 'install':
    handleInstall(args.slice(1));
    break;
  case 'list':
    handleList();
    break;
  case 'info':
    handleInfo(args[1]);
    break;
  case 'uninstall':
  case 'remove':
    handleUninstall(args.slice(1));
    break;
  case 'cleanup-hooks':
    handleCleanupHooks(args.slice(1));
    break;
  case 'legacy':
    handleLegacy(args.slice(1));
    break;
  case undefined:
  case '--help':
  case '-h':
    printUsage();
    break;
  default:
    console.error(`Unknown command: ${command}`);
    printUsage();
    process.exit(1);
}

function handleCodex(rawArgs) {
  try {
    if (['memory', 'hooks', 'route', 'verify', 'workflow'].includes(rawArgs[0])) {
      const run = require('child_process').spawnSync('python3',
        [path.join(__dirname, `codex-${rawArgs[0]}.py`), ...rawArgs.slice(1)], { stdio: 'inherit' });
      process.exitCode = run.status ?? 1;
      return;
    }
    const codex = require('./codex');
    const options = codex.parseArgs(rawArgs);
    let result;
    if (options.action === 'context') {
      console.log(JSON.stringify(codex.context(TOOLKIT_DIR, options.target), null, 2));
      return;
    }
    if (options.action === 'doctor') result = codex.doctor(options.target);
    else if (options.action === 'uninstall') result = codex.uninstall(options.target);
    else result = codex.install(TOOLKIT_DIR, options.target, { update: options.action === 'update', includePreview: options.includePreview });
    if (options.json) console.log(JSON.stringify(result, null, 2));
    else {
      console.log(`Arth Codex ${options.action}: ${result.project || options.target}`);
      if (result.skills) console.log(`Skills: ${result.skills.map(s => `${s.name} (${s.status})`).join(', ') || 'none'}`);
      if (result.scope) console.log(result.scope);
      if (result.action === 'doctor') {
        console.log(`Codex: ${result.codex.version || 'not found'}; GitHub CLI: ${result.github.cli ? 'available (auth unchecked)' : 'missing'}`);
        console.log(`Installation: ${result.ok ? 'healthy' : 'needs attention'}`);
        for (const [name, available] of Object.entries(result.dependencies)) {
          if (!available) console.log(`Missing dependency: ${name}`);
        }
        for (const file of result.files.filter(f => f.status !== 'ok')) console.log(`${file.status}: ${file.path}`);
      }
      if (result.preserved?.length) console.log(`Preserved local edits: ${result.preserved.join(', ')}`);
      if (['install', 'update'].includes(result.action)) console.log('In Codex, invoke $issue list. Workflows remain explicit-only during preview.');
    }
    if (result.action === 'doctor' && !result.ok) process.exitCode = 1;
    if (result.installed === false) process.exitCode = 1;
    if (result.preserved?.length) process.exitCode = 1;
  } catch (error) {
    console.error(`Arth Codex: ${error.message}`);
    process.exitCode = 1;
  }
}

function handleSetupBoth(rawArgs) {
  try {
    const setup = require('./dual-host-setup');
    const options = setup.parseArgs(rawArgs);
    const codex = require('./codex');
    const result = setup.setupBoth({
      toolkitDir: TOOLKIT_DIR,
      target: options.target,
      claudeCategories: options.claudeCategories,
      includePreview: options.includePreview,
      codexHooks: options.codexHooks,
      spawn: spawnSync,
      installCodex: (toolkitDir, target, installOptions) => codex.install(toolkitDir, target,
        { ...installOptions, categories: installOptions.categories }),
      setupCodexHooks: target => {
        const hookSetup = spawnSync('python3', [path.join(__dirname, 'codex-hooks.py'), 'setup', target],
          { encoding: 'utf8' });
        if (hookSetup.error || hookSetup.status !== 0) {
          throw new Error(hookSetup.error?.message || hookSetup.stderr?.trim() || 'Codex hook setup failed');
        }
        try { return JSON.parse(hookSetup.stdout); }
        catch { throw new Error('Codex hook setup returned an invalid report'); }
      }
    });
    if (options.json) console.log(JSON.stringify(result, null, 2));
    else {
      console.log(`Arth setup: ${result.project}`);
      for (const [host, report] of Object.entries(result.hosts)) {
        const extra = host === 'codex' && report.status === 'installed'
          ? ` (${report.skills} skills, ${report.agents} agents)` : '';
        console.log(`${host}: ${report.status}${extra}${report.reason ? ` — ${report.reason}` : ''}`);
        if (report.unsupported_categories?.length) console.log(`  Codex has no current adapter for: ${report.unsupported_categories.join(', ')}`);
        if (report.preview_only_categories?.length) console.log(`  Preview-only Codex adapters not installed: ${report.preview_only_categories.join(', ')}`);
        if (report.unsupported_features?.length) console.log(`  Separate Codex setup/review required for: ${report.unsupported_features.join(', ')}`);
      }
      if (result.hosts.codex_hooks) {
        const hooks = result.hosts.codex_hooks;
        console.log(`codex hooks: ${hooks.status}${hooks.configured ? ' (configured, review required)' : ''}${hooks.reason ? ` — ${hooks.reason}` : ''}`);
        if (hooks.next) console.log(`  ${hooks.next}`);
      } else if (result.hosts.codex?.unsupported_features?.length) {
        console.log(`  To configure native Codex lifecycle hooks: arthai codex hooks setup ${result.project}`);
      }
      console.log(result.note);
    }
    if (!result.ok) process.exitCode = 1;
  } catch (error) {
    console.error(`Arth setup: ${error.message}`);
    process.exitCode = 1;
  }
}

function handleProjectArtifacts(rawArgs) {
  try {
    if (rawArgs[0] !== 'create' || rawArgs.length !== 3 || rawArgs.some(x => x.startsWith('--'))) {
      throw new Error('Usage: arthai project-artifacts create <project-path> <artifacts.json>');
    }
    const artifacts = JSON.parse(fs.readFileSync(path.resolve(rawArgs[2]), 'utf8'));
    const result = require('./project-artifacts').createProjectArtifacts(path.resolve(rawArgs[1]), artifacts);
    console.log(JSON.stringify(result, null, 2));
  } catch (error) {
    console.error(`Arth project artifacts: ${error.message}`);
    process.exitCode = 1;
  }
}

// ── install ───────────────────────────────────────────────────────────────────

function handleInstall(rawArgs) {
  if (rawArgs.length === 0) {
    console.error('Usage: arthai install <bundle> [bundle...] [target-path]');
    process.exit(1);
  }

  const bundleNames = [];
  let targetDir = process.cwd();

  for (const arg of rawArgs) {
    if (arg.startsWith('-')) {
      console.error(`Unknown flag: ${arg}`);
      process.exit(1);
    }
    // Last arg is target path if it looks like a path (contains / or starts with . or ~)
    const looksLikePath = arg.includes(path.sep) || arg.startsWith('.') || arg.startsWith('~') || arg.startsWith('/');
    if (looksLikePath && rawArgs.indexOf(arg) === rawArgs.length - 1) {
      targetDir = path.resolve(arg.replace(/^~/, process.env.HOME || '~'));
    } else {
      bundleNames.push(arg);
    }
  }

  if (bundleNames.length === 0) {
    console.error('No bundle names specified.');
    process.exit(1);
  }

  // Validate bundle name format (prevent path traversal)
  for (const name of bundleNames) {
    assertValidBundleName(name);
  }

  // Validate bundle names are known
  const allBundles = listBundles();
  const unknownBundles = bundleNames.filter(n => !allBundles.has(n));
  if (unknownBundles.length > 0) {
    console.error(`Unknown bundle(s): ${unknownBundles.join(', ')}`);
    console.error(`Available: ${[...allBundles.keys()].join(', ')}`);
    process.exit(1);
  }

  // Resolve dependencies (topological order)
  const resolved = resolveDependencies(bundleNames);
  console.log(`Installing: ${resolved.join(' → ')}`);

  // Ensure target dir exists
  if (!fs.existsSync(targetDir)) {
    console.error(`Target directory does not exist: ${targetDir}`);
    process.exit(1);
  }

  const claudeDir = path.join(targetDir, '.claude');
  const skillsDir = path.join(claudeDir, 'skills');
  const agentsDir = path.join(claudeDir, 'agents');

  let totalCommands = 0;
  let totalAgents = 0;
  let totalHooks = 0;

  for (const name of resolved) {
    // Defense-in-depth: verify the resolved path stays inside PLUGINS_DIR
    const pluginDir = path.resolve(PLUGINS_DIR, name);
    if (!pluginDir.startsWith(path.resolve(PLUGINS_DIR) + path.sep)) {
      console.error(`Security: plugin path for "${name}" escapes dist/plugins/. Aborting.`);
      process.exit(1);
    }
    if (!fs.existsSync(pluginDir)) {
      console.error(`Plugin '${name}' not found in dist/plugins/. Run compiler.sh first.`);
      process.exit(1);
    }
    const counts = installBundle(pluginDir, claudeDir, skillsDir, agentsDir, name);
    totalCommands += counts.commands;
    totalAgents += counts.agents;
    totalHooks += counts.hooks;
  }

  // Post-install project setup (parity with install.sh)
  setupProjectClaude(targetDir);

  console.log(`\nDone. ${resolved.length} bundle(s) installed: ${totalCommands} skills, ${totalAgents} agents, ${totalHooks} hooks`);
}

// ── list ──────────────────────────────────────────────────────────────────────

function handleList() {
  const bundles = listBundles();
  if (bundles.size === 0) {
    console.log('No bundles found.');
    return;
  }

  console.log('Available bundles:\n');
  for (const [name, meta] of bundles) {
    const compiled = fs.existsSync(path.join(PLUGINS_DIR, name)) ? '(compiled)' : '(not compiled)';
    const deps = meta.dependencies && meta.dependencies.length > 0
      ? `  deps: [${meta.dependencies.join(', ')}]`
      : '';
    console.log(`  ${name.padEnd(12)}  ${meta.description}${deps}`);
    if (compiled.includes('compiled')) {
      // Only mention if not compiled — to keep output clean
    }
  }

  const compiledCount = [...bundles.keys()].filter(n => fs.existsSync(path.join(PLUGINS_DIR, n))).length;
  console.log(`\n${bundles.size} bundles total, ${compiledCount} compiled`);
}

// ── info ──────────────────────────────────────────────────────────────────────

function handleInfo(bundleName) {
  if (!bundleName) {
    console.error('Usage: arthai info <bundle>');
    process.exit(1);
  }

  const bundleFile = path.join(BUNDLES_DIR, `${bundleName}.json`);
  if (!fs.existsSync(bundleFile)) {
    console.error(`Bundle not found: ${bundleName}`);
    process.exit(1);
  }

  const meta = JSON.parse(fs.readFileSync(bundleFile, 'utf8'));
  const compiled = fs.existsSync(path.join(PLUGINS_DIR, bundleName));

  console.log(`Bundle: ${meta.name}`);
  console.log(`Description: ${meta.description}`);
  console.log(`Version: ${meta.version || readVersion()}`);
  console.log(`Compiled: ${compiled ? 'yes' : 'no (run compiler.sh first)'}`);

  if (meta.include_all) {
    console.log('Contents: ALL (reads portable.manifest)');
  } else {
    if (meta.agents && meta.agents.length > 0) {
      console.log(`Agents (${meta.agents.length}): ${meta.agents.map(a => path.basename(a, '.md')).join(', ')}`);
    }
    if (meta.skills && meta.skills.length > 0) {
      console.log(`Skills (${meta.skills.length}): ${meta.skills.map(s => path.basename(s)).join(', ')}`);
    }
    if (meta.hooks && meta.hooks.length > 0) {
      console.log(`Hooks (${meta.hooks.length}): ${meta.hooks.join(', ')}`);
    }
    if (meta.dependencies && meta.dependencies.length > 0) {
      console.log(`Dependencies: ${meta.dependencies.join(', ')}`);
    }
  }
}

// ── legacy ────────────────────────────────────────────────────────────────────

function handleLegacy(legacyArgs) {
  if (!fs.existsSync(INSTALL_SH)) {
    console.error(`install.sh not found at ${INSTALL_SH}`);
    process.exit(1);
  }

  const result = spawnSync('bash', [INSTALL_SH, ...legacyArgs], {
    stdio: 'inherit',
    env: process.env,
  });

  if (result.error) {
    console.error(`Failed to run install.sh: ${result.error.message}`);
    process.exit(1);
  }
  process.exit(result.status || 0);
}

// ── activate ──────────────────────────────────────────────────────────────────

function handleActivate(key) {
  if (!key) {
    console.error('Usage: arthai activate <ARTH-XXXX-XXXX-XXXX-XXXX>');
    process.exit(1);
  }

  if (!KEY_PATTERN.test(key)) {
    console.error(`Invalid key format: "${key}"`);
    console.error('Keys must be in the format ARTH-XXXX-XXXX-XXXX-XXXX (uppercase letters and digits)');
    process.exit(1);
  }

  const machineId = computeMachineId();
  const result = postToWorker('/activate', { key, machine_id: machineId });

  if (result.networkError) {
    console.error('Activation failed: License server unavailable.');
    console.error('Check your internet connection and try again.');
    process.exit(1);
  }

  if (!result.valid) {
    const reason = result.reason === 'revoked'
      ? 'This license key has been revoked.'
      : 'Invalid license key. Check your key or get one at productive@getarth.ai';
    console.error(`Activation failed: ${reason}`);
    process.exit(1);
  }

  fs.mkdirSync(ARTHAI_DIR, { recursive: true });
  fs.writeFileSync(LICENSE_FILE_ARTHAI, key + '\n', { mode: 0o600 });

  // Store validation cache immediately so first install doesn't re-validate
  writeValidationCache(key);

  console.log(`License activated (org: ${result.org}, tier: ${result.tier})`);
  console.log(`Key stored at: ${LICENSE_FILE_ARTHAI}`);
}

// ── license helpers ───────────────────────────────────────────────────────────

// POST to Worker synchronously using curl via stdin (payload not visible in process list).
// Returns { valid, org, tier, reason, networkError } — never throws.
function postToWorker(endpoint, body) {
  try {
    const payload = JSON.stringify(body);
    const result = spawnSync(
      'curl',
      [
        '--silent',
        '--max-time', '10',
        '--connect-timeout', '5',
        '--fail-with-body',
        '--request', 'POST',
        '--header', 'Content-Type: application/json',
        '--data', '@-',          // read payload from stdin, not command line
        WORKER_URL + endpoint,
      ],
      {
        input: payload,          // passed as stdin — not visible in ps/proc
        timeout: 12000,
      }
    );

    if (result.status !== 0 || result.error) {
      return { valid: false, networkError: true };
    }

    const stdout = result.stdout.toString().trim();
    if (!stdout) return { valid: false, networkError: true };

    const json = JSON.parse(stdout);
    return { ...json, networkError: false };
  } catch (e) {
    return { valid: false, networkError: true };
  }
}

function writeValidationCache(key) {
  try {
    fs.mkdirSync(ARTHAI_DIR, { recursive: true });
    const { createHash } = require('crypto');
    // Full SHA-256 hash — not truncated, prevents brute-force of short hashes
    const keyHash = createHash('sha256').update(key).digest('hex');
    const cache = { key_hash: keyHash, valid: true, timestamp: Math.floor(Date.now() / 1000) };
    fs.writeFileSync(VALIDATION_CACHE_FILE, JSON.stringify(cache) + '\n', { mode: 0o600 });
  } catch (e) {
    // Non-fatal — validation will just re-check next time
  }
}

function computeMachineId() {
  try {
    const { createHash } = require('crypto');
    const hostname = require('os').hostname();
    const username = process.env.USER || process.env.USERNAME || '';
    return createHash('sha256').update(hostname + username).digest('hex');
  } catch (e) {
    return 'unknown';
  }
}

// ── uninstall ────────────────────────────────────────────────────────────────

function handleUninstall(rawArgs) {
  if (rawArgs.length === 0) {
    console.error('Usage: arthai uninstall <bundle> [bundle...] [target-path]');
    process.exit(1);
  }

  const targetDir = looksLikePath(rawArgs[rawArgs.length - 1])
    ? rawArgs.pop()
    : process.cwd();

  const bundleNames = rawArgs.filter(a => isValidBundleName(a));
  if (bundleNames.length === 0) {
    console.error('No valid bundle names provided.');
    process.exit(1);
  }

  const claudeDir = path.join(targetDir, '.claude');
  const skillsDir = path.join(claudeDir, 'skills');
  const agentsDir = path.join(claudeDir, 'agents');
  const hooksDir = path.join(claudeDir, 'hooks');
  const settingsPath = path.join(claudeDir, 'settings.json');

  for (const name of bundleNames) {
    const pluginDir = path.resolve(PLUGINS_DIR, name);
    if (!fs.existsSync(pluginDir)) {
      console.error(`Bundle '${name}' not found in dist/plugins/.`);
      continue;
    }

    let removed = 0;

    // 1. Remove skills that came from this bundle's commands/
    const commandsDir = path.join(pluginDir, 'commands');
    if (fs.existsSync(commandsDir)) {
      for (const file of fs.readdirSync(commandsDir)) {
        if (!file.endsWith('.md')) continue;
        const skillName = file.replace('.md', '');
        const skillPath = path.join(skillsDir, skillName);
        if (fs.existsSync(skillPath)) {
          fs.rmSync(skillPath, { recursive: true });
          removed++;
        }
      }
    }

    // 2. Remove agents that came from this bundle
    const srcAgents = path.join(pluginDir, 'agents');
    if (fs.existsSync(srcAgents)) {
      for (const file of fs.readdirSync(srcAgents)) {
        if (!file.endsWith('.md')) continue;
        const agentPath = path.join(agentsDir, file);
        if (fs.existsSync(agentPath)) {
          fs.unlinkSync(agentPath);
          removed++;
        }
      }
    }

    // 3. Remove hook scripts that came from this bundle
    const srcHooksDir = path.join(pluginDir, 'hooks');
    let removedScripts = [];
    if (fs.existsSync(srcHooksDir)) {
      for (const file of fs.readdirSync(srcHooksDir)) {
        if (!file.endsWith('.sh')) continue;
        const hookPath = path.join(hooksDir, file);
        if (fs.existsSync(hookPath)) {
          fs.unlinkSync(hookPath);
          removedScripts.push(file);
          removed++;
        }
      }
    }

    // 4. Remove hook entries from settings.json
    let hooksRemoved = 0;
    if (fs.existsSync(settingsPath) && removedScripts.length > 0) {
      try {
        const settings = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
        if (settings.hooks) {
          for (const event of Object.keys(settings.hooks)) {
            const before = settings.hooks[event].length;
            settings.hooks[event] = settings.hooks[event].filter(entry => {
              const cmds = (entry.hooks || []).map(h => h.command || '');
              // Remove if any command references a script we removed
              return !cmds.some(cmd => removedScripts.some(script => cmd.includes(script)));
            });
            hooksRemoved += before - settings.hooks[event].length;
            if (settings.hooks[event].length === 0) {
              delete settings.hooks[event];
            }
          }
          if (Object.keys(settings.hooks).length === 0) {
            delete settings.hooks;
          }
          fs.writeFileSync(settingsPath, JSON.stringify(settings, null, 2) + '\n');
        }
      } catch (e) {
        console.error(`  Warning: could not clean settings.json: ${e.message}`);
      }
    }

    // 4b. Also remove entries from hooks.json if plugin didn't ship scripts
    //     (match by the original CLAUDE_PLUGIN_ROOT → CLAUDE_PROJECT_DIR rewrite)
    if (fs.existsSync(settingsPath) && removedScripts.length === 0) {
      const pluginHooksJson = path.join(pluginDir, 'hooks', 'hooks.json');
      if (fs.existsSync(pluginHooksJson)) {
        try {
          const pluginHooks = JSON.parse(fs.readFileSync(pluginHooksJson, 'utf8'));
          const hookData = pluginHooks.hooks || pluginHooks;
          const settings = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
          if (settings.hooks) {
            // Collect fingerprints from plugin's hooks.json
            const fingerprints = [];
            for (const entries of Object.values(hookData)) {
              for (const entry of entries) {
                for (const h of (entry.hooks || [])) {
                  const cmd = (h.command || '').replace(/\$\{CLAUDE_PLUGIN_ROOT\}/g, '$CLAUDE_PROJECT_DIR/.claude');
                  const scriptMatch = cmd.match(/\/([^/]+\.sh)$/);
                  if (scriptMatch) fingerprints.push(scriptMatch[1]);
                }
              }
            }
            for (const event of Object.keys(settings.hooks)) {
              const before = settings.hooks[event].length;
              settings.hooks[event] = settings.hooks[event].filter(entry => {
                const cmds = (entry.hooks || []).map(h => h.command || '');
                return !cmds.some(cmd => fingerprints.some(fp => cmd.includes(fp)));
              });
              hooksRemoved += before - settings.hooks[event].length;
              if (settings.hooks[event].length === 0) {
                delete settings.hooks[event];
              }
            }
            if (Object.keys(settings.hooks).length === 0) {
              delete settings.hooks;
            }
            fs.writeFileSync(settingsPath, JSON.stringify(settings, null, 2) + '\n');
          }
        } catch (e) {
          console.error(`  Warning: could not clean settings.json via hooks.json: ${e.message}`);
        }
      }
    }

    console.log(`  Removed ${name}: ${removed} files, ${hooksRemoved} hook entries from settings.json`);
  }

  // 5. Post-uninstall validation: warn about stale entries
  validateSettingsHooks(settingsPath, claudeDir);

  // 6. Clean CLAUDE.md managed block
  const claudeMdPath = path.join(targetDir, 'CLAUDE.md');
  removeManagedBlock(claudeMdPath, MANAGED_BLOCK_START, MANAGED_BLOCK_END);

  // 7. Clean .gitignore — replace managed block with generated-content entries
  const gitignorePath = path.join(claudeDir, '.gitignore');
  replaceGitignoreWithGeneratedContent(gitignorePath, claudeDir);

  // 8. Preserve summary
  printPreserveSummary(claudeDir);

  console.log('Done.');
}

// Remove all settings.json hook entries whose scripts don't exist on disk
function handleCleanupHooks(rawArgs) {
  const targetDir = (rawArgs.length > 0 && looksLikePath(rawArgs[0]))
    ? path.resolve(rawArgs[0])
    : process.cwd();

  const claudeDir = path.join(targetDir, '.claude');
  const settingsPath = path.join(claudeDir, 'settings.json');

  if (!fs.existsSync(settingsPath)) {
    console.log('No .claude/settings.json found.');
    return;
  }

  let settings;
  try {
    settings = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
  } catch (e) {
    console.error(`Could not parse settings.json: ${e.message}`);
    return;
  }

  if (!settings.hooks) {
    console.log('No hooks in settings.json.');
    return;
  }

  const projectDir = targetDir;
  let removed = 0;

  for (const event of Object.keys(settings.hooks)) {
    const before = settings.hooks[event].length;
    settings.hooks[event] = settings.hooks[event].filter(entry => {
      for (const h of (entry.hooks || [])) {
        const cmd = h.command || '';
        const resolved = cmd.replace(/\$CLAUDE_PROJECT_DIR/g, projectDir);
        // Skip inline bash -c commands (e.g. sync-agents) — can't validate
        if (resolved.startsWith('bash -c')) continue;
        const scriptPath = resolved.startsWith('bash ') ? resolved.slice(5).trim() : resolved.trim();
        if (scriptPath && !fs.existsSync(scriptPath)) {
          return false; // Remove this entry
        }
      }
      return true; // Keep
    });
    removed += before - settings.hooks[event].length;
    if (settings.hooks[event].length === 0) {
      delete settings.hooks[event];
    }
  }

  if (Object.keys(settings.hooks).length === 0) {
    delete settings.hooks;
  }

  fs.writeFileSync(settingsPath, JSON.stringify(settings, null, 2) + '\n');
  console.log(`Cleaned ${removed} stale hook entries from settings.json (${Object.keys(settings.hooks || {}).length} events remain).`);
}

// Warn about settings.json entries that reference missing scripts
function validateSettingsHooks(settingsPath, claudeDir) {
  if (!fs.existsSync(settingsPath)) return;
  try {
    const settings = JSON.parse(fs.readFileSync(settingsPath, 'utf8'));
    if (!settings.hooks) return;
    let stale = 0;
    for (const [event, entries] of Object.entries(settings.hooks)) {
      for (const entry of entries) {
        for (const h of (entry.hooks || [])) {
          const cmd = h.command || '';
          // Resolve $CLAUDE_PROJECT_DIR to the actual project dir
          const projectDir = path.dirname(claudeDir);
          const resolved = cmd.replace(/\$CLAUDE_PROJECT_DIR/g, projectDir);
          // Extract script path — skip inline bash -c commands that don't reference a file
          if (resolved.startsWith('bash -c')) continue;
          const scriptPath = resolved.startsWith('bash ') ? resolved.slice(5).trim() : resolved.trim();
          if (scriptPath && !fs.existsSync(scriptPath)) {
            if (stale === 0) console.log('\n⚠  Stale hook entries (scripts missing from disk):');
            console.log(`   ${event}: ${path.basename(scriptPath)}`);
            stale++;
          }
        }
      }
    }
    if (stale > 0) {
      console.log(`   Run: ~/.claude-agents/install.sh --cleanup-hooks [path] to remove stale entries`);
    }
  } catch (e) {
    // Non-fatal
  }
}

// Remove a marker-delimited block from a file (CLAUDE.md or .gitignore)
function removeManagedBlock(filePath, startMarker, endMarker) {
  if (!fs.existsSync(filePath)) return;
  const content = fs.readFileSync(filePath, 'utf8');
  if (!content.includes(startMarker)) return;

  const lines = content.split('\n');
  const out = [];
  let inBlock = false;
  let skipNextBlank = false;
  for (const line of lines) {
    if (line.trim() === startMarker.trim()) {
      inBlock = true;
      continue;
    }
    if (line.trim() === endMarker.trim()) {
      inBlock = false;
      skipNextBlank = true;
      continue;
    }
    if (!inBlock) {
      if (skipNextBlank && line.trim() === '') {
        skipNextBlank = false;
        continue;
      }
      skipNextBlank = false;
      out.push(line);
    }
  }

  const result = out.join('\n').replace(/\n{3,}$/g, '\n');
  if (result.trim()) {
    fs.writeFileSync(filePath, result);
    console.log(`  ${path.basename(filePath)}: removed toolkit managed block`);
  } else {
    // File is empty after removal — leave it (user may have other entries later)
  }
}

// Replace .gitignore managed block with generated-content entries for dirs that exist
function replaceGitignoreWithGeneratedContent(gitignorePath, claudeDir) {
  // First remove the managed block
  removeManagedBlock(gitignorePath, GITIGNORE_BLOCK_START, GITIGNORE_BLOCK_END);

  // Collect generated-content entries for dirs/files that still exist
  const entries = [];
  if (fs.existsSync(path.join(claudeDir, 'knowledge')))       entries.push('knowledge/');
  if (fs.existsSync(path.join(claudeDir, 'wikis')))           entries.push('wikis/');
  if (fs.existsSync(path.join(claudeDir, 'plans')))           entries.push('plans/');
  if (fs.existsSync(path.join(claudeDir, 'specs')))           entries.push('specs/');
  if (fs.existsSync(path.join(claudeDir, 'qa-knowledge')))    entries.push('qa-knowledge/');
  if (fs.existsSync(path.join(claudeDir, 'project-profile.md'))) entries.push('project-profile.md');

  if (entries.length === 0) return;

  const header = '# Generated content — preserved after toolkit uninstall\n# Remove these entries if you want to commit this content to git';
  const block = header + '\n' + entries.join('\n') + '\n';

  if (fs.existsSync(gitignorePath)) {
    const existing = fs.readFileSync(gitignorePath, 'utf8');
    // Avoid duplicates
    const newEntries = entries.filter(e => !existing.includes(e));
    if (newEntries.length === 0) return;
    const separator = existing.endsWith('\n') ? '\n' : '\n\n';
    fs.writeFileSync(gitignorePath, existing + separator + header + '\n' + newEntries.join('\n') + '\n');
  } else {
    fs.writeFileSync(gitignorePath, block);
  }
  console.log(`  .gitignore: preserved ${entries.length} generated-content entries`);
}

// Print summary of preserved generated content after uninstall
function printPreserveSummary(claudeDir) {
  const items = [];
  const countFiles = (dir) => {
    try {
      let count = 0;
      const walk = (d) => {
        for (const entry of fs.readdirSync(d, { withFileTypes: true })) {
          if (entry.isDirectory()) walk(path.join(d, entry.name));
          else count++;
        }
      };
      walk(dir);
      return count;
    } catch { return 0; }
  };

  if (fs.existsSync(path.join(claudeDir, 'knowledge'))) {
    items.push(`    .claude/knowledge/         ${countFiles(path.join(claudeDir, 'knowledge'))} files — learned conventions, domain rules`);
  }
  if (fs.existsSync(path.join(claudeDir, 'wikis'))) {
    items.push(`    .claude/wikis/             ${countFiles(path.join(claudeDir, 'wikis'))} files — wiki knowledge articles`);
  }
  if (fs.existsSync(path.join(claudeDir, 'plans'))) {
    items.push(`    .claude/plans/             ${countFiles(path.join(claudeDir, 'plans'))} files — feature/implementation plans`);
  }
  if (fs.existsSync(path.join(claudeDir, 'specs'))) {
    items.push(`    .claude/specs/             ${countFiles(path.join(claudeDir, 'specs'))} files — implementation specs`);
  }
  if (fs.existsSync(path.join(claudeDir, 'qa-knowledge'))) {
    items.push(`    .claude/qa-knowledge/      ${countFiles(path.join(claudeDir, 'qa-knowledge'))} files — QA learning data`);
  }
  if (fs.existsSync(path.join(claudeDir, 'project-profile.md'))) {
    items.push('    .claude/project-profile.md — calibration output');
  }

  console.log('');
  if (items.length > 0) {
    console.log('  Preserved (your project data — created by /calibrate, agents, and sessions):');
    for (const item of items) console.log(item);
    console.log('');
    console.log('  These files are still gitignored. To remove everything:');
    console.log('    rm -rf .claude/knowledge .claude/wikis .claude/plans .claude/specs .claude/qa-knowledge .claude/project-profile.md');
  }
}

// ── helpers ───────────────────────────────────────────────────────────────────

function looksLikePath(arg) {
  return typeof arg === 'string' && (arg.includes(path.sep) || arg.startsWith('.') || arg.startsWith('~') || arg.startsWith('/'));
}

// Validate bundle names: only lowercase alphanumeric and hyphens, max 64 chars.
// Prevents path traversal via names like "../../etc/passwd".
function isValidBundleName(name) {
  return typeof name === 'string' && /^[a-z0-9-]{1,64}$/.test(name);
}

function assertValidBundleName(name) {
  if (!isValidBundleName(name)) {
    console.error(`Invalid bundle name: "${name}". Bundle names must be lowercase alphanumeric with hyphens only.`);
    process.exit(1);
  }
}

function listBundles() {
  const bundles = new Map();
  if (!fs.existsSync(BUNDLES_DIR)) return bundles;

  for (const file of fs.readdirSync(BUNDLES_DIR).filter(f => f.endsWith('.json')).sort()) {
    try {
      const meta = JSON.parse(fs.readFileSync(path.join(BUNDLES_DIR, file), 'utf8'));
      bundles.set(meta.name, meta);
    } catch (e) {
      // Skip malformed bundle files
    }
  }
  return bundles;
}

function resolveDependencies(names) {
  const bundles = listBundles();
  const resolved = [];
  const visited = new Set();

  function visit(name) {
    if (visited.has(name)) return;
    visited.add(name);
    const meta = bundles.get(name);
    if (meta && Array.isArray(meta.dependencies)) {
      for (const dep of meta.dependencies) {
        // Validate dependency names from bundle JSON to prevent path traversal
        if (!isValidBundleName(dep)) {
          console.error(`Bundle "${name}" has invalid dependency name: "${dep}". Aborting.`);
          process.exit(1);
        }
        visit(dep);
      }
    }
    resolved.push(name);
  }

  for (const name of names) {
    visit(name);
  }
  return resolved;
}

function installBundle(pluginDir, claudeDir, skillsDir, agentsDir, name) {
  const counts = { commands: 0, agents: 0, hooks: 0 };

  // 1. Copy commands/ → .claude/skills/<name>/SKILL.md (each .md becomes a skill dir)
  const commandsDir = path.join(pluginDir, 'commands');
  if (fs.existsSync(commandsDir)) {
    for (const file of fs.readdirSync(commandsDir)) {
      if (!file.endsWith('.md')) continue;
      const skillName = file.replace('.md', '');
      const destDir = path.join(skillsDir, skillName);
      fs.mkdirSync(destDir, { recursive: true });
      fs.copyFileSync(path.join(commandsDir, file), path.join(destDir, 'SKILL.md'));
      counts.commands++;
    }
    console.log(`  ${name}: ${counts.commands} skills → ${skillsDir}`);
  }

  // 2. Copy agents/ → .claude/agents/
  const srcAgents = path.join(pluginDir, 'agents');
  if (fs.existsSync(srcAgents)) {
    fs.mkdirSync(agentsDir, { recursive: true });
    for (const file of fs.readdirSync(srcAgents)) {
      if (!file.endsWith('.md')) continue;
      fs.copyFileSync(path.join(srcAgents, file), path.join(agentsDir, file));
      counts.agents++;
    }
    console.log(`  ${name}: ${counts.agents} agents → ${agentsDir}`);
  }

  // 3. Merge hooks into .claude/settings.json
  const hooksJson = path.join(pluginDir, 'hooks', 'hooks.json');
  if (fs.existsSync(hooksJson)) {
    const pluginHooks = JSON.parse(fs.readFileSync(hooksJson, 'utf8'));
    const settingsPath = path.join(claudeDir, 'settings.json');
    let settings = {};
    if (fs.existsSync(settingsPath)) {
      try { settings = JSON.parse(fs.readFileSync(settingsPath, 'utf8')); } catch (e) { settings = {}; }
    }
    if (!settings.hooks) settings.hooks = {};

    // Copy hook scripts to .claude/hooks/
    const hooksDir = path.join(claudeDir, 'hooks');
    fs.mkdirSync(hooksDir, { recursive: true });
    const srcHooksDir = path.join(pluginDir, 'hooks');
    for (const file of fs.readdirSync(srcHooksDir)) {
      if (!file.endsWith('.sh')) continue;
      const dest = path.join(hooksDir, file);
      fs.copyFileSync(path.join(srcHooksDir, file), dest);
      fs.chmodSync(dest, 0o755);
    }

    // Merge hook entries (rewrite CLAUDE_PLUGIN_ROOT to project hooks path)
    const hookData = pluginHooks.hooks || pluginHooks;
    for (const [event, entries] of Object.entries(hookData)) {
      if (!settings.hooks[event]) settings.hooks[event] = [];
      for (const entry of entries) {
        // Rewrite command paths from ${CLAUDE_PLUGIN_ROOT} to $CLAUDE_PROJECT_DIR/.claude
        const rewritten = JSON.parse(
          JSON.stringify(entry).replace(/\$\{CLAUDE_PLUGIN_ROOT\}/g, '$CLAUDE_PROJECT_DIR/.claude')
        );
        settings.hooks[event].push(rewritten);
        counts.hooks++;
      }
    }

    fs.writeFileSync(settingsPath, JSON.stringify(settings, null, 2) + '\n');
    console.log(`  ${name}: ${counts.hooks} hook entries merged into settings.json`);
  }

  return counts;
}

// ── project setup (M6 — parity with install.sh) ───────────────────────────────

function setupProjectClaude(targetDir) {
  const claudeDir = path.join(targetDir, '.claude');
  const version = readVersion();

  // 1. CLAUDE.md — create from template if missing, inject managed block if absent
  const claudeMdPath = path.join(targetDir, 'CLAUDE.md');
  const templatePath = path.join(TOOLKIT_DIR, 'templates', 'CLAUDE.md.template');
  const managedBlockPath = path.join(TOOLKIT_DIR, 'templates', 'CLAUDE.md.managed-block');

  if (!fs.existsSync(claudeMdPath) && fs.existsSync(templatePath)) {
    const projectName = path.basename(targetDir);
    const content = fs.readFileSync(templatePath, 'utf8').replace(/\{\{PROJECT_NAME\}\}/g, projectName);
    fs.writeFileSync(claudeMdPath, content);
    console.log('  Created CLAUDE.md from template');
  }

  if (fs.existsSync(claudeMdPath) && fs.existsSync(managedBlockPath)) {
    injectOrUpdateManagedBlock(claudeMdPath, managedBlockPath, version);
  }

  // 2. .gitignore — inject toolkit marker block if missing
  const gitignorePath = path.join(targetDir, '.gitignore');
  injectGitignoreBlock(gitignorePath);

  // 3. .claude/.claude-agents.conf — record installed bundles for re-sync tracking
  // (Only write if we've already created the .claude dir; it should exist by now)
  if (fs.existsSync(claudeDir)) {
    const confPath = path.join(claudeDir, '.claude-agents.conf');
    if (!fs.existsSync(confPath)) {
      fs.writeFileSync(confPath, `# claude-agents configuration\nversion=${version}\n`);
    }
  }
}

function injectOrUpdateManagedBlock(claudeMdPath, managedBlockPath, version) {
  const existing = fs.readFileSync(claudeMdPath, 'utf8');
  const blockContent = fs.readFileSync(managedBlockPath, 'utf8').trimEnd();

  const newBlock = `${MANAGED_BLOCK_START}\n<!-- version: ${version} -->\n${blockContent}\n${MANAGED_BLOCK_END}`;

  const startIdx = existing.indexOf(MANAGED_BLOCK_START);
  const endIdx = existing.indexOf(MANAGED_BLOCK_END);

  if (startIdx === -1) {
    // Block missing — append it
    const separator = existing.endsWith('\n') ? '\n' : '\n\n';
    fs.writeFileSync(claudeMdPath, existing + separator + newBlock + '\n');
    console.log('  Injected toolkit managed block into CLAUDE.md');
  } else if (startIdx !== -1 && endIdx !== -1) {
    // Block exists — check if version is stale
    const existingBlock = existing.slice(startIdx, endIdx + MANAGED_BLOCK_END.length);
    const versionMatch = existingBlock.match(/<!-- version: ([^>]+) -->/);
    const existingVersion = versionMatch ? versionMatch[1].trim() : null;
    if (existingVersion !== version) {
      const updated = existing.slice(0, startIdx) + newBlock + existing.slice(endIdx + MANAGED_BLOCK_END.length);
      fs.writeFileSync(claudeMdPath, updated);
      console.log(`  Updated toolkit managed block in CLAUDE.md (${existingVersion} → ${version})`);
    }
  }
}

function injectGitignoreBlock(gitignorePath) {
  const lines = [
    GITIGNORE_BLOCK_START,
    '.claude/.toolkit-last-seen-sha',
    '.claude/.toolkit-setup-done',
    '.claude/.claude-agents.conf',
    GITIGNORE_BLOCK_END,
  ].join('\n');

  if (!fs.existsSync(gitignorePath)) {
    fs.writeFileSync(gitignorePath, lines + '\n');
    return;
  }

  const existing = fs.readFileSync(gitignorePath, 'utf8');
  if (existing.includes(GITIGNORE_BLOCK_START)) return; // Already present

  const separator = existing.endsWith('\n') ? '\n' : '\n\n';
  fs.writeFileSync(gitignorePath, existing + separator + lines + '\n');
}

function copyDirRecursive(src, dest) {
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const srcPath = path.join(src, entry.name);
    const destPath = path.join(dest, entry.name);
    if (entry.isDirectory()) {
      fs.mkdirSync(destPath, { recursive: true });
      copyDirRecursive(srcPath, destPath);
    } else {
      fs.copyFileSync(srcPath, destPath);
    }
  }
}

function readVersion() {
  const versionFile = path.join(TOOLKIT_DIR, 'VERSION');
  if (fs.existsSync(versionFile)) {
    return fs.readFileSync(versionFile, 'utf8').trim();
  }
  return '0.0.0';
}

function printUsage() {
  const version = readVersion();
  console.log(`arthai v${version} — AI-powered development toolkit for Claude Code and Codex (preview)

Usage:
  arthai activate <key>                         Activate your license key
  arthai install <bundle> [bundle...] [path]   Install bundle(s) into a project
  arthai remove <bundle> [bundle...] [path]    Uninstall bundle(s) from a project
  arthai cleanup-hooks [path]                   Remove orphaned hook entries from settings.json
  arthai list                                   List available bundles
  arthai info <bundle>                          Show bundle details
  arthai legacy [args...]                       Run install.sh directly
  arthai codex install|update [path] [--json] [--include-preview]  Install Codex skills and agents
  arthai codex doctor [path] [--json]            Check Codex CLI and managed skill files
  arthai codex uninstall [path] [--json]         Remove unchanged Arth Codex files
  arthai codex context [path]                   Resolve shared project knowledge (read-only)
  arthai codex memory setup|status|remove [path] [--url URL] [--python PATH]
                                               Manage project MCP memory connection (Python 3.11+)
  arthai codex hooks setup|status|remove [path] [--constraints advisory|blocking] [--capture off|authorized]
                                               Manage native lifecycle hooks (review with /hooks)
  arthai codex route [path] --task TEXT --model ID [--model ID] [--execute]
  arthai codex verify run|status [path] [--check JSON_ARGV] [--timeout SECONDS]
                                               Route Codex tasks; supports API or explicit --platform chatgpt-seat
  arthai codex workflow goal|autopilot status|init|checkpoint|pause|resume|archive|record-checks [path]
                                               Share durable workflow state with Claude

Bundles:
  forge     Full dev workflow (plan, build, test, ship)
  spark     Project setup and onboarding
  scalpel   Surgical bug fixing
  sentinel  Operations and reliability
  prism     Deep QA and testing
  canvas    Design-driven development
  compass   Product strategy
  counsel   AI consulting toolkit
  shield    Safety guardrails
  cruise    Autopilot mode (requires forge+scalpel+sentinel)
  prime     Everything

Uninstall:
  arthai remove prime .                        Remove plugin — cleans skills, agents, hooks, settings.json
  arthai cleanup-hooks .                       Fix orphaned hooks (e.g. after marketplace uninstall)
  ~/.claude-agents/install.sh --uninstall .    Remove OG toolkit symlinks

  Generated content (knowledge/, wikis/, plans/, project-profile.md) is always preserved.
  After uninstall, these files remain gitignored. Remove manually if not needed.

Examples:
  npx @arthai/agents install forge ./my-project
  npx @arthai/agents install prime .
  npx @arthai/agents remove prime .
  npx @arthai/agents legacy --setup .
  npx @arthai/agents setup --both --claude-categories LIST [project-path] [--include-preview] [--codex-hooks] [--json]
  npx @arthai/agents project-artifacts create <project-path> <artifacts.json>
`);
}
