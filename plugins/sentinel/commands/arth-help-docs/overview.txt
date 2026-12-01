# Arth Sarathi

Arth Sarathi is a Claude Code plugin of workflow skills, such as `/fix`, `/pr` and `/qa`, that run on your machine with every hook and network host documented.

The name is the Sanskrit word for the charioteer who guides. You type a goal, and a team of specialist agents does the steps a careful engineer would do: find the root cause, change the code, test it and explain what changed.

<!-- version-stamp:start -->
Tested on Arth Sarathi 1.0.2 (commit eaede405) with Claude Code 2.1.154 or later, on 2026-12-01.
<!-- version-stamp:end -->


## Before you install: what it does on your machine

- **What runs:** 58 shell hooks registered with Claude Code, listed one by one in [what runs on your machine](docs/what-runs-on-your-machine.md#hooks).
- **What leaves your machine:** nothing of ours by default; the hooks only use tools you already set up, such as `gh`. See [hosts](docs/what-runs-on-your-machine.md#hosts).
- **Ports:** anything Arth starts listens on 127.0.0.1 only. See [ports](docs/what-runs-on-your-machine.md#ports-and-processes).
- **What it writes:** a block in your project's `CLAUDE.md` (only when git does not track it), ignore lines in `.git/info/exclude`, and state files in `.claude/`. See [files](docs/what-runs-on-your-machine.md#files-it-writes).
- **Leaving:** the [uninstall](docs/uninstall.md) page removes every part, one step at a time, and keeps your data unless you ask.

<!-- disclosure:start -->
**What Arth Decisions sends, and when**

- Arth Decisions is Off by default.
- Local (LM Studio or Ollama) needs no key and sends nothing out of your machine.
- Online needs your own key. It sends redacted, trimmed Arth Decisions questions to TypeSafe Jev.
- OTEL stays local: Arth Intelligence sends data only to a port on 127.0.0.1.
- There is no telemetry without opt-in.
<!-- disclosure:end -->

## Quickstart

You need [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) 2.1.154 or later, on macOS or Linux. There is no account, licence key or invite.

1. In Claude Code, add the marketplace and install the plugin:

<!-- install:start -->
```text
/plugin marketplace add ArthTech-AI/sarathi
/plugin install prime@sarathi
```
<!-- install:end -->

2. Quit Claude Code and start it again in a git project, so that it loads the hooks.
3. Run the guided setup. It works on this machine only, asks two questions and needs no login (or type `/arth-setup local` to accept the defaults):

```text
/arth-setup
```

4. Let it learn your project. `/arth-setup` offers this as its last step; you can also run it yourself at any time:

```text
/calibrate
```

5. Use the work skills. Each one reads what `/calibrate` wrote:

- A feature: `/planning csv-export -- let users download their orders as CSV`, then `/implementation-plan csv-export`, then `/implement csv-export`. `/implement` needs the plan `/implementation-plan` writes.
- A bug: `/fix "the login page returns 500 when the email has a plus sign"`.
- Before you merge: `/qa` to run the checks, then `/pr` to open the pull request.

From a terminal, this command does the same as step 1:

```bash
claude plugin marketplace add ArthTech-AI/sarathi && claude plugin install prime@sarathi
```

The full walk-through, with a sample bug to fix, takes about 5 minutes of your own steps plus the time the fix runs: [install and first fix](docs/install-and-first-fix.md).

## What's included

- **Workflow skills.** `/fix`, `/pr`, `/qa`, `/planning`, `/implement`, `/review-pr` and more. Type `/` in Claude Code to see them all. Each skill sends a small team of specialist agents through the steps.
- **Project knowledge.** `/calibrate` reads your code once and writes what it learned (conventions, domain rules, patterns) to `.claude/knowledge/`. Skills read it before they write code. A built-in knowledge graph keeps the same facts in `.claude/knowledge/graph/graph.jsonl`, updated at the end of each session.
- **Routing.** A hook reads each prompt and suggests the skill or agent that fits. `model-policy.yml` sets which Claude model tier each agent uses. If you choose a second provider or a local model in `/arth-setup`, a model router on 127.0.0.1 sends execution agents there, and Claude keeps planning and review. [Memory and routing](docs/memory-and-routing.md) explains both.
- **Guard hooks.** Checks before risky shell commands and edits, lint after edits, test summaries. Every hook is listed in [what runs on your machine](docs/what-runs-on-your-machine.md#hooks).
- **Arth Decisions.** Optional, off by default. See [Arth Decisions and privacy](docs/arth-decisions-and-privacy.md).

## What needs Docker

| Part | Needs Docker | What it is |
|---|---|---|
| Skills and hooks (`/fix`, `/pr`, `/qa` and the rest) | No | The plugin itself |
| Arth Decisions | No | Off by default. Local uses LM Studio or Ollama on your machine |
| Arth Intelligence dashboard | Yes | A local dashboard on 127.0.0.1 that shows what each session did and what it cost. See [run the dashboard](https://github.com/ArthTech-AI/arth-intelligence-core/blob/main/docs/run-the-dashboard.md) |

## Docs

| Page | Read it when |
|---|---|
| [Install and first fix](docs/install-and-first-fix.md) | You are starting out |
| [What runs on your machine](docs/what-runs-on-your-machine.md) | You want to check every hook, port, file and host before you trust it |
| [Memory and routing](docs/memory-and-routing.md) | You want to know what `/calibrate` writes, how skills use it, and how prompts and models are routed |
| [Arth Decisions and privacy](docs/arth-decisions-and-privacy.md) | You want to know what the Off, Local and Online modes send |
| [Upgrade](docs/upgrade.md) | A new version is out |
| [Uninstall](docs/uninstall.md) | You want to remove some or all of it |
| [Troubleshooting](docs/troubleshooting.md) | A step did not do what the page said |

Inside Claude Code, `/arth-help <question>` answers from these same pages, with no network call.

## Arth projects

| Repository | What it is |
|---|---|
| [ArthTech-AI/sarathi](https://github.com/ArthTech-AI/sarathi) | This plugin: skills, hooks, project knowledge and routing for Claude Code |
| [ArthTech-AI/arth-intelligence-core](https://github.com/ArthTech-AI/arth-intelligence-core) | The local dashboard for your Claude Code sessions |

Arth Memory and Arth Router are coming later, as separate projects.

<!-- editions:start -->
**Core and team editions**

This repository is the core edition. It runs on one machine for one person, needs no account and no licence key, and nothing in it is locked. A separate team edition adds shared servers for a whole team. It is a commercial product and none of its code is in this repository.
<!-- editions:end -->

Using Arth with a team? See what Pro / Team adds and join the waitlist: https://getarth.ai/pro

## Why the name

In Sanskrit, *sārathi* means charioteer: the one who holds the reins, reads the ground, and keeps the horses steady while the warrior faces the fight.

The best-known *sārathi* in Indian story is Krishna. On the morning of the great war at Kurukshetra, Arjuna, the finest archer of his age, asks to be driven into the open ground between the two armies. He wants to see whom he has to fight. He sees teachers, cousins, old friends. His bow slips from his hand and he sits down in the chariot, unable to go on. Krishna had promised not to take up arms in that war. He doesn't take the bow or fight in Arjuna's place. He stays at the reins and talks to him. He helps Arjuna see the situation clearly, reminds him what he is there to do, and leaves the choice with him. That conversation became the Bhagavad Gita. Krishna then drives him through eighteen days of battle: he positions the chariot, warns of what is coming, and turns it when turning is wiser than charging.

That is the relationship we wanted for this tool. You are the one in the fight: the codebase, the deadline, the bug at two in the morning. Arth Sarathi doesn't take your place. It holds the reins on the parts that wear you down. It reads the ground first, steers each task to the right workflow, warns you before a risky step, and checks the work before it leaves your hands. The decisions stay yours, as the bow stayed Arjuna's.

The company name carries the other half. *Artha* is Sanskrit for meaning and purpose, and also for prosperity: the aim a person works toward. Arth is the goal, and Arth Sarathi is the guide that keeps you headed there.

## Licence and contributing

Apache-2.0, with some files under MIT; see `NOTICE` for which. Contributions are welcome under the Developer Certificate of Origin: see `CONTRIBUTING.md`. Report security issues as described in `SECURITY.md`, not in a public issue.
