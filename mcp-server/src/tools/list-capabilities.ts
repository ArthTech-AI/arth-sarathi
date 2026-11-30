import { parseManifest } from "../utils/manifest-parser.js";
import { parseAllAgents } from "../utils/agent-parser.js";
import { parseAllSkills } from "../utils/skill-parser.js";

const ROLE_AGENTS: Record<string, string[]> = {
  pm: [
    "product-manager", "gtm-expert", "competitive-analyst",
    "stakeholder-reporter", "meeting-prep", "user-researcher",
    "content-strategist", "architect",
  ],
  founder: [
    "product-manager", "gtm-expert", "competitive-analyst",
    "stakeholder-reporter", "meeting-prep", "user-researcher",
    "content-strategist", "architect", "frontend", "python-backend",
  ],
  designer: [
    "design-studio-think", "design-studio-critique", "design-studio-create",
    "product-manager", "user-researcher",
  ],
  marketer: [
    "gtm-expert", "competitive-analyst", "content-strategist",
    "stakeholder-reporter", "meeting-prep", "user-researcher",
  ],
};

const ROLE_SKILLS: Record<string, string[]> = {
  pm: ["templates", "planning", "wizard", "onboard", "share", "welcome"],
  founder: ["templates", "planning", "wizard", "implement", "pr", "onboard", "share", "welcome"],
  designer: ["templates", "planning", "wizard", "onboard", "share", "welcome"],
  marketer: ["templates", "wizard", "onboard", "share", "welcome"],
};

export function listCapabilities(toolkitRoot: string, role?: string) {
  const manifest = parseManifest(toolkitRoot);
  const allAgents = parseAllAgents(toolkitRoot, manifest.agents);
  const allSkills = parseAllSkills(toolkitRoot, manifest.skills);

  let agents = allAgents;
  let skills = allSkills;

  if (role && role in ROLE_AGENTS) {
    const allowedAgents = ROLE_AGENTS[role];
    const allowedSkills = ROLE_SKILLS[role] || [];
    agents = allAgents.filter((a) => allowedAgents.includes(a.name));
    skills = allSkills.filter((s) => allowedSkills.includes(s.name));
  }

  return {
    role: role || "all",
    agents: agents.map((a) => ({
      name: a.name,
      description: a.description,
      model: a.model,
    })),
    skills: skills
      .filter((s) => s.userInvocable)
      .map((s) => ({
        name: s.name,
        description: s.description,
        usage: s.arguments ? `/${s.name} ${s.arguments}` : `/${s.name}`,
      })),
    total: {
      agents: agents.length,
      skills: skills.filter((s) => s.userInvocable).length,
    },
  };
}
