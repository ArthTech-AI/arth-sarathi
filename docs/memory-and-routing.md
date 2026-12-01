# Memory and routing

<!-- version-stamp:start -->
Tested on Arth Sarathi 1.0.2 (commit eaede405) with Claude Code 2.1.154 or later, on 2026-12-01.
<!-- version-stamp:end -->

**What this page covers:** what `/calibrate` writes about your project, how the knowledge graph is built and read, how prompts and models are routed, and how to view, edit or reset each part. **Time:** about 5 minutes to read.

Memory and routing are built into Arth Sarathi, so there is nothing to install or turn on. Memory is a set of plain files in your project, and routing is two prompt hooks plus one policy file. Neither runs a database or a server, and neither opens a port. The one exception is the optional model router, described in [local models and a second provider](#local-models-and-a-second-provider).

A shared memory server and a hosted routing service for teams are part of the separate team edition. They are not in this repository, and nothing on this page needs them.

## The order to run things

1. `/arth-setup` once per machine. Its last step offers `/calibrate`.
2. `/calibrate` once per project, before the work skills.
3. The work skills. For a feature: `/planning csv-export -- let users download their orders as CSV`, then `/implementation-plan csv-export`, then `/implement csv-export` (it needs the plan `/implementation-plan` writes). For a bug: `/fix "the login page returns 500 when the email has a plus sign"`. Before you merge: `/qa`, then `/pr`.

If `.claude/project-profile.md` does not exist yet, `/planning`, `/implement` and `/fix` print one line, `Tip: run /calibrate first so this skill knows your project's conventions.`, and carry on.

## What /calibrate writes

`/calibrate` scans your code with a few agents, then shows what it found and what it recommends. It asks before it installs anything, with three answers: **Install all**, **Pick items** or **Skip**.

It always writes `.claude/project-profile.md`: the architecture, coding conventions, domain model and testing style it found.

Unless you pick **Skip**, it also writes the knowledge base in `.claude/knowledge/`:

| Path | What is in it |
|---|---|
| `shared/conventions.md` | Coding rules for this project |
| `shared/domain.md` | Business rules that the code does not make obvious |
| `shared/patterns.md` | How the code is structured, so new code can follow it |
| `shared/vocabulary.md` | What the project calls things |
| `shared/decisions.md` | Choices the team made and the reasons for them |
| `shared/best-practices.md` | Practices taken from your code, or common ones for your stack when the code is small |
| `agents/` | Notes each agent writes as it learns, created the first time an agent writes one |
| `external/sources.md` | Where knowledge lives outside the code |
| `meta/` | Hashes of key project files and simple stats, used to spot when the project has changed since the last run |
| `graph/graph.jsonl` | The knowledge graph, built from the `shared/` files (next section) |

Other ways to run it:

- `/calibrate rescan` scans again after big changes, shows what changed, asks before it updates the profile, and rebuilds the graph.
- `/calibrate status` shows when the project was last calibrated and the knowledge base stats.
- `/calibrate recommend` shows recommendations from the existing profile and installs nothing.
- `/calibrate best-practices` writes `shared/best-practices.md`, after a full calibration if the project has none yet.

At the start of a session, if a key project file such as `package.json` or `pyproject.toml` changed since the last calibration, the briefing says so and suggests `/calibrate rescan`.

## The knowledge graph

The graph is an index of the `shared/` markdown files, so a skill can pull the few entries that match a task instead of reading every file.

### How it is built

The `kg-ingest.sh` script reads each `.claude/knowledge/shared/*.md` file and makes one node per `###` heading. A node holds the heading, the text under it, keywords taken from that text, a type and a weight. The type comes from the file name: `patterns.md` gives patterns, `domain.md` domain rules, `decisions.md` decisions, `vocabulary.md` vocabulary, and the other files conventions. It writes all nodes to `.claude/knowledge/graph/graph.jsonl`: one header line, then one JSON object per node. The same input always gives the same file.

### When it is built or refreshed

- at the end of `/calibrate` and `/calibrate rescan`;
- by `/arth-setup local`;
- at the start of a session, if the `shared/` files exist and the graph is missing or older than any of them;
- at the end of a session, in the background, if a `shared/` file changed in the last 60 minutes.

### How skills read it

`/fix`, `/planning`, `/implement`, `/qa`, `/pr`, `/review-pr`, `/ci-fix` and several others run `kg-query.sh` with keywords from the task. It ranks nodes by keyword overlap and weight and returns the best few. If the graph is missing or older than the markdown, the skill skips it. Either way the skill still reads the markdown files directly, so the graph adds context and never replaces it.

### How skills add to it

When a skill learns something, it can call `kg-write.sh`, which adds a node to the graph or, if the same node is already there, raises its weight. `/fix`, for example, writes what a bug taught it both to a `shared/` file and to the graph, and keeps incident notes in `.claude/qa-knowledge/`.

## Session notes

When a session ends, a hook writes a short note to `last-session.md` in Claude Code's own memory folder for the project, under `~/.claude/projects/`. It holds the branch, the last commit, uncommitted files, open tasks and the last few assistant messages. It is a plain markdown file that the hook rewrites at the end of each session.

## View, edit and reset

Everything above is a file you can open in any editor.

- **View.** Read the markdown in `.claude/knowledge/shared/` and `.claude/project-profile.md`. To see the graph: `head -3 .claude/knowledge/graph/graph.jsonl`.
- **Edit.** Change the markdown files directly. Keep one rule or fact per `###` heading so it becomes its own node. The graph picks up the change at the next session start. Do not edit `graph.jsonl` by hand; it is rebuilt from the markdown.
- **Reset the graph.** Delete `.claude/knowledge/graph/graph.jsonl`. The next session start builds it again from the markdown.
- **Start over.** Delete `.claude/knowledge/` and `.claude/project-profile.md`, then run `/calibrate`.
- **Git.** Arth Sarathi does not add these files to `.gitignore`. Commit the markdown if you want others on the project to share it. There is no need to commit `graph.jsonl`, because it is rebuilt from the markdown.

## Prompt routing

Two hooks read every prompt you type. Both are shell scripts that run on your machine and exit. Neither makes a network call unless you set it up to; [what runs on your machine](what-runs-on-your-machine.md#prompt-routing) lists the exceptions.

- **`triage-router.sh`** adds a routing table to Claude's context: which skill or agent fits which kind of task. It adds the full table on the first prompt of a session, again after two hours, and when you ask which skills or agents exist. After that it adds a short reminder. Short follow-ups such as "yes, go ahead" get nothing. A greeting is sent to `/onboard`.
- **`intent-classifier.sh`** suggests one skill when your prompt clearly reads like one: `/fix` for a bug, `/planning` then `/implement` for a new feature, `/qa` for tests, `/goal` for a measurable target, `/autopilot` for a backlog. It stays quiet when you typed a slash command yourself, when the prompt is under three words, or while a `/goal` is running. It is a hint, not a redirect.

Two skills go with them:

- `/routing` shows the full routing table again and, if you describe a task, scores it and names the skill, agent or built-in tool to use.
- `/router` is for a separate routing service that is not in this repository. It needs `ARTH_ROUTER_URL`, which is not set by default. Without it, you do not need `/router`.

## Model choice per agent

`model-policy.yml`, which ships with the plugin, sets the Claude model tier for each agent: `opus`, `sonnet`, `haiku`, or `inherit` (use the same model as the skill that started it). An entry can also set a reasoning effort and a fallback tier, used if a model is retired. Skills read this file before they start agents. If the file is missing, they use the tiers written in each skill.

## Local models and a second provider

By default every model call goes to Claude. The `/arth-setup` question **Where should AI models run?** can change that:

- **Claude only** changes nothing.
- **Claude + one cloud provider** needs that provider's API key.
- **Claude + one local runtime** uses a model in LM Studio or Ollama on your machine.

For the last two, setup checks that the model answers, including a tool call, through the model router before it points Claude Code at it. The model router is a local process on `127.0.0.1:4000`. It passes Claude requests to Anthropic unchanged and sends the execution agents' requests to the model you chose. Claude keeps planning and review. After you confirm, setup adds two keys, `ANTHROPIC_BASE_URL` and `ANTHROPIC_DEFAULT_SONNET_MODEL`, to `.claude/settings.local.json` in that project, writes a `model-policy.override.yml`, and keeps the router's files in `~/.arthai/proxy/`. If the router is down when a session starts, the session-start hook starts it again; set `ARTH_PROXY_AUTOSTART=0` to stop that.

To go back to Claude only, run `/arth-setup switch off models`. It removes the settings keys it added, stops the router and deletes the override and router config. It does not touch your keys.
