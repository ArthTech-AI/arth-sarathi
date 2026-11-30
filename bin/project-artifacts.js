'use strict';

const fs = require('node:fs');
const path = require('node:path');

const SLUG = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

function text(value, field) {
  if (typeof value !== 'string' || !value.trim() || value.includes('\0')) {
    throw new Error(`${field} must be a non-empty string`);
  }
  return value.trim();
}

function validateArtifacts(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) throw new Error('Artifact input must be an object');
  const result = {};
  for (const kind of ['agents', 'skills']) {
    const items = input[kind] ?? [];
    if (!Array.isArray(items)) throw new Error(`${kind} must be an array`);
    const seen = new Set();
    result[kind] = items.map((item, index) => {
      if (!item || typeof item !== 'object' || Array.isArray(item)) throw new Error(`${kind}[${index}] must be an object`);
      const name = text(item.name, `${kind}[${index}].name`);
      if (!SLUG.test(name)) throw new Error(`Invalid ${kind.slice(0, -1)} name: ${name}`);
      if (seen.has(name)) throw new Error(`Duplicate ${kind.slice(0, -1)} name: ${name}`);
      seen.add(name);
      return { name, description: text(item.description, `${kind}[${index}].description`),
        instructions: text(item.instructions, `${kind}[${index}].instructions`) };
    });
  }
  return result;
}

function destinations(artifacts) {
  const files = [];
  for (const agent of artifacts.agents) {
    const front = `---\nname: ${agent.name}\ndescription: ${JSON.stringify(agent.description)}\n---\n\n`;
    files.push([`.claude/agents/${agent.name}.md`, `${front}${agent.instructions}\n`]);
    files.push([`.codex/agents/${agent.name}.toml`,
      `name = ${JSON.stringify(agent.name)}\ndescription = ${JSON.stringify(agent.description)}\ndeveloper_instructions = ${JSON.stringify(agent.instructions)}\n`]);
  }
  for (const skill of artifacts.skills) {
    const content = `---\nname: ${skill.name}\ndescription: ${JSON.stringify(skill.description)}\n---\n\n${skill.instructions}\n`;
    files.push([`.claude/skills/${skill.name}/SKILL.md`, content]);
    files.push([`.agents/skills/${skill.name}/SKILL.md`, content]);
  }
  return files;
}

function mkdirSafe(root, relative, createdDirs) {
  let current = root;
  for (const part of relative.split('/').filter(Boolean)) {
    current = path.join(current, part);
    try {
      const info = fs.lstatSync(current);
      if (info.isSymbolicLink() || !info.isDirectory()) throw new Error(`Unsafe artifact directory: ${current}`);
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      fs.mkdirSync(current, { mode: 0o755 });
      createdDirs.push(current);
    }
  }
}

function createProjectArtifacts(project, input) {
  const root = fs.realpathSync(project);
  if (!fs.statSync(root).isDirectory()) throw new Error('Project path must be a directory');
  const artifacts = validateArtifacts(input);
  const files = destinations(artifacts);
  if (!files.length) return { created: [], agents: [], skills: [] };
  const createdDirs = [];
  const createdFiles = [];
  try {
    for (const skill of artifacts.skills) {
      for (const relative of [`.claude/skills/${skill.name}`, `.agents/skills/${skill.name}`]) {
        try {
          const info = fs.lstatSync(path.join(root, relative));
          throw new Error(`Preserved existing skill directory; resolve manually: ${relative}${info.isSymbolicLink() ? ' (symlink)' : ''}`);
        } catch (error) {
          if (error.code !== 'ENOENT') throw error;
        }
      }
    }
    for (const [relative] of files) {
      const parent = path.dirname(relative);
      mkdirSafe(root, parent, createdDirs);
      const destination = path.join(root, relative);
      try {
        const info = fs.lstatSync(destination);
        throw new Error(`Preserved existing file; resolve manually: ${relative}${info.isSymbolicLink() ? ' (symlink)' : ''}`);
      } catch (error) {
        if (error.code !== 'ENOENT') throw error;
      }
    }
    for (const [relative, content] of files) {
      const destination = path.join(root, relative);
      fs.writeFileSync(destination, content, { flag: 'wx', mode: 0o644 });
      createdFiles.push(destination);
    }
  } catch (error) {
    for (const file of createdFiles.reverse()) {
      try { fs.unlinkSync(file); } catch { /* preserve the original error */ }
    }
    for (const dir of createdDirs.reverse()) {
      try { fs.rmdirSync(dir); } catch { /* non-empty directories may be user-owned */ }
    }
    throw error;
  }
  return { created: files.map(([relative]) => relative), agents: artifacts.agents.map(x => x.name),
    skills: artifacts.skills.map(x => x.name) };
}

module.exports = { validateArtifacts, createProjectArtifacts };
