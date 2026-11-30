---
name: explore
description: Fast codebase exploration using Haiku. Use for finding files, searching code, understanding structure.
user-invocable: true
---

# Explore Skill

Use the explore-light agent to answer the user's exploration query efficiently with Haiku.

## Instructions

1. Parse the user's query from the skill arguments
2. Spawn the explore-light agent using the Task tool with:
   - `subagent_type: "explore-light"`
   - `model: "haiku"`
   - `prompt: <user's exploration query>`
3. Return the agent's findings to the user

## Example Usage

```
User: /explore find all API route handlers
Action: Spawn explore-light agent with prompt "find all API route handlers"

User: /explore how does authentication work
Action: Spawn explore-light agent with prompt "how does authentication work in this codebase"

User: /explore where is the database schema defined
Action: Spawn explore-light agent with prompt "where is the database schema defined"
```

## When to Use

- Finding files by pattern or name
- Searching for specific functions, classes, or patterns
- Understanding directory structure
- Quick "where is X" questions
- Summarizing code organization

## Cost Benefit

This skill uses Haiku (~60x cheaper than Opus) for exploration tasks that don't require deep reasoning.
