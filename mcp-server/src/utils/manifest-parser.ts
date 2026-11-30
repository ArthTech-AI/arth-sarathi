import { readFileSync } from "node:fs";
import { join } from "node:path";

export interface ManifestEntry {
  type: "agent" | "skill" | "skill-dir" | "hook" | "railway-skill-dir";
  path: string;
}

export interface ParsedManifest {
  agents: string[];
  skills: string[];
  hooks: string[];
  railwaySkills: string[];
}

export function parseManifest(toolkitRoot: string): ParsedManifest {
  const manifestPath = join(toolkitRoot, "portable.manifest");
  const content = readFileSync(manifestPath, "utf-8");

  const result: ParsedManifest = {
    agents: [],
    skills: [],
    hooks: [],
    railwaySkills: [],
  };

  for (const line of content.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;

    const [type, path] = trimmed.split(/\s+/, 2);
    if (!type || !path) continue;

    switch (type) {
      case "agent":
        result.agents.push(path);
        break;
      case "skill":
      case "skill-dir":
        result.skills.push(path);
        break;
      case "hook":
        result.hooks.push(path);
        break;
      case "railway-skill-dir":
        result.railwaySkills.push(path);
        break;
    }
  }

  return result;
}
