import { getTemplates } from "./get-templates.js";

export interface TemplateExecution {
  template: string;
  agent: string;
  prompt: string;
  instructions: string;
}

const TEMPLATE_PROMPTS: Record<string, (topic: string) => string> = {
  "product-brief": (topic) =>
    `Write a product brief for: ${topic}\n\nRead the project's CLAUDE.md for context. Structure the brief with: Problem statement, Target user, Desired outcome, Success metrics, Scope, Open questions. Write in plain language. Under 500 words.`,

  "launch-plan": (topic) =>
    `Write a launch plan for: ${topic}\n\nRead the project's CLAUDE.md for context. Structure with: What is launching, Who it is for, Positioning, Channels, Timeline (4 weeks), Success metrics, Risks. Write in plain language. Under 600 words.`,

  "status-report": (_topic) =>
    `Generate a project status report. Read git history, open PRs, merged PRs, and open issues to produce a plain-English summary of project health. Follow your report format exactly.`,

  "design-critique": (topic) =>
    `Critique this design: ${topic}\n\nStructure with: Design intent, First impressions, Principles evaluation (Dieter Rams' 10 principles), Accessibility notes, Recommendations (top 3-5). Write for a non-technical audience.`,

  "meeting-briefing": (topic) =>
    `Generate a pre-meeting briefing for: ${topic}\n\nRead git history, open PRs, merged PRs, and open issues. Classify the meeting type. Structure with: What You Need to Know, What Shipped Recently, What's In Progress, Open Questions, Suggested Talking Points. Under 500 words. No jargon.`,

  "blog-post": (topic) =>
    `Write a blog post about: ${topic}\n\nRead the project's CLAUDE.md, README.md, and recent git history. Ground all claims in real product capabilities. Structure with: Headline, Hook, Body (3-5 key points), Takeaway, CTA. Aim for 800-1200 words. Use PAS or AIDA framework.`,

  "user-persona": (topic) =>
    `Generate behavior-based user personas for: ${topic}\n\nStructure each persona with: Persona name (verb phrase), Behavior pattern, Motivation (JTBD), Current pain, Trigger, Success looks like. Generate 3-5 personas max. Ground in observed behavior.`,
};

export function runTemplate(
  type: string,
  topic: string
): TemplateExecution | { error: string } {
  const templates = getTemplates();
  const template = templates.find((t) => t.type === type);

  if (!template) {
    return {
      error: `Unknown template type: "${type}". Available types: ${templates.map((t) => t.type).join(", ")}`,
    };
  }

  const promptFn = TEMPLATE_PROMPTS[type];
  if (!promptFn) {
    return { error: `No prompt template defined for: ${type}` };
  }

  return {
    template: type,
    agent: template.agent,
    prompt: promptFn(topic),
    instructions: `To execute this template, send the prompt above to the "${template.agent}" agent. The agent will read project context and generate the deliverable.`,
  };
}
