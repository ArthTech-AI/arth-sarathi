import { readFileSync, existsSync } from "node:fs";
import { join, basename } from "node:path";
import matter from "gray-matter";

export interface SkillInfo {
  name: string;
  description: string;
  userInvocable: boolean;
  arguments: string;
  content: string;
  filePath: string;
}

export function parseSkill(toolkitRoot: string, skillPath: string): SkillInfo {
  // Skills can be single .md files or directories with SKILL.md
  let fullPath: string;
  if (skillPath.endsWith(".md")) {
    fullPath = join(toolkitRoot, skillPath);
  } else {
    fullPath = join(toolkitRoot, skillPath, "SKILL.md");
  }

  if (!existsSync(fullPath)) {
    throw new Error(`Skill not found: ${fullPath}`);
  }

  const raw = readFileSync(fullPath, "utf-8");
  const { data, content } = matter(raw);

  return {
    name: data.name || basename(skillPath, ".md"),
    description: data.description || "",
    userInvocable: data["user-invocable"] === true,
    arguments: data.arguments || "",
    content,
    filePath: skillPath,
  };
}

export function parseAllSkills(
  toolkitRoot: string,
  skillPaths: string[]
): SkillInfo[] {
  const skills: SkillInfo[] = [];
  for (const path of skillPaths) {
    try {
      skills.push(parseSkill(toolkitRoot, path));
    } catch {
      // Skip skills that can't be parsed
    }
  }
  return skills;
}
