# Arth Decisions and privacy

<!-- version-stamp:start -->
Tested on Arth Sarathi 1.0.2 (commit eaede405) with Claude Code 2.1.154 or later, on 2026-12-01.
<!-- version-stamp:end -->

**What you'll get:** what Arth Decisions does, what each of its modes sends and where, and how to keep everything on your machine. **Time:** 5 minutes to read.

<!-- disclosure:start -->
**What Arth Decisions sends, and when**

- Arth Decisions is Off by default.
- Local (LM Studio or Ollama) needs no key and sends nothing out of your machine.
- Online needs your own key. It sends redacted, trimmed Arth Decisions questions to TypeSafe Jev.
- OTEL stays local: Arth Intelligence sends data only to a port on 127.0.0.1.
- There is no telemetry without opt-in.
<!-- disclosure:end -->

## What Arth Decisions is

Some skills stop at small yes-or-no questions: is this test failure flaky, is this change a bug fix or a feature, which review depth fits this pull request. Without Arth Decisions, each skill answers with its own fixed rules. With it, a model trained for short decisions answers the question, and the skill uses that answer.

The skills that ask such questions include `/qa`, `/pr`, `/review-pr`, `/ci-fix` and `/fix`. A failed, slow or missing answer never blocks a skill: it goes back to its fixed rules.

## The modes

| Mode | Needs | What leaves your machine | How the answer is used |
|---|---|---|---|
| Off (the default) | Nothing | Nothing | Not asked. Skills use their fixed rules |
| Local | LM Studio or Ollama running a model on your machine | Nothing | Shadow only: the answer is logged next to the fixed rule's answer, and the fixed rule decides |
| Online | Your own key for TypeSafe Jev | The short question, built from a trimmed diff or log tail, with secrets removed. No screenshots, no whole files | You choose at setup: shadow (logged only) or enforce (the answer decides) |

## Turn it on or off

Arth Decisions is turned on in the guided setup: run `/arth-setup` and tick **Arth Decisions** in the product list. Unticked means Off. Ticking the box is the consent; it is never ticked for you. Your answer to **Where should AI models run?** picks the mode: **Claude + one local runtime** gives Local, the other two give Online.

For Online, the setup prints a command for you to run in your own terminal, which stores the key in `~/.arthai/.env` (readable only by you). The key never passes through the chat.

To change it later, in Claude Code:

```text
/arth-setup switch off decisions
/arth-setup switch shadow decisions
/arth-setup switch enforce decisions
```

`switch off` keeps your key and the decision log. The settings live in an Arth Decisions settings file in your project's `.claude/` folder. To remove that file as well, use `/arth-setup uninstall decisions`; see [uninstall](uninstall.md).

## Keep it fully local

- Leave **Arth Decisions** unticked (Off), or choose Local.
- For Local, LM Studio and Ollama must load the model with a context large enough for the question. In LM Studio, check the loaded context with `lms ps`. For Ollama, set `OLLAMA_CONTEXT_LENGTH` before it starts, because its default is too small.
- Leave **intelligence** unticked, or keep its default Local setup, which sends OTEL data only to 127.0.0.1.
- Do not set `ARTH_ROUTER_URL`. See [what runs on your machine](what-runs-on-your-machine.md#prompt-routing).

## Where Online sends data

Online sends each question to TypeSafe Jev's own API, with your key. If you also stored a Cloudflare key pair, Cloudflare Workers AI is used as a fallback while that API is down. Each answer, its cost and its latency are written to a decision log in your project's `.claude/qa-knowledge/` folder. That log stays on your machine.

## See what it decided

Shadow mode never changes what a skill does. It records, for each question, the model's answer next to the fixed rule's answer, so you can compare them before you let it decide. While it is on, the session briefing shows one line with the mode and where answers come from, and the end of `/arth-setup` prints the command that shows a table of answers per question.

## Related pages

- [What runs on your machine](what-runs-on-your-machine.md): every hook and host.
- [Uninstall](uninstall.md): remove Arth Decisions and its log.
