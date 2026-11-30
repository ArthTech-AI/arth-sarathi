export interface TemplateInfo {
  type: string;
  description: string;
  requiresInput: boolean;
  agent: string;
}

export function getTemplates(): TemplateInfo[] {
  return [
    {
      type: "product-brief",
      description: "Define a feature or product for your team",
      requiresInput: true,
      agent: "product-manager",
    },
    {
      type: "launch-plan",
      description: "Plan how to bring something to market",
      requiresInput: true,
      agent: "gtm-expert",
    },
    {
      type: "status-report",
      description: "Summarize project progress for stakeholders",
      requiresInput: false,
      agent: "stakeholder-reporter",
    },
    {
      type: "design-critique",
      description: "Evaluate a design against proven principles",
      requiresInput: true,
      agent: "design-studio-critique",
    },
    {
      type: "meeting-briefing",
      description: "Prepare for an upcoming meeting with project context",
      requiresInput: true,
      agent: "meeting-prep",
    },
    {
      type: "blog-post",
      description: "Write a blog post grounded in your product's real capabilities",
      requiresInput: true,
      agent: "content-strategist",
    },
    {
      type: "user-persona",
      description: "Generate behavior-based personas from research data",
      requiresInput: true,
      agent: "user-researcher",
    },
  ];
}
