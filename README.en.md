# DreamCycle

<div align="center">

## An Autonomous Maintenance Agent for Team Knowledge (ReAct + OpenViking)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Pydantic](https://img.shields.io/badge/Config-Pydantic%20v2-E92063.svg?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![OpenViking](https://img.shields.io/badge/Storage-OpenViking-7EE7D5.svg)](https://github.com/volcengine/OpenViking)
[![中文](https://img.shields.io/badge/README-中文-111827.svg)](./README.md)

**Replace manual nightly knowledge audits with an LLM that repairs team-memory decay under conservative guardrails.**

</div>

---

## Table of Contents

- [What is DreamCycle](#what-is-dreamcycle)
- [Design Constraints](#design-constraints)
- [Maintenance Jobs](#maintenance-jobs)
- [Architecture](#architecture)
- [Installation](#installation)
- [Configuration](#configuration)
- [Command Line](#command-line)
- [Personal Sources and Team Target](#personal-sources-and-team-target)
- [Relationship with teamEvolver](#relationship-with-teamevolver)
- [Project Layout](#project-layout)
- [Development](#development)

---

## What is DreamCycle

Team knowledge accumulated over long collaboration keeps decaying: semantic redundancy, staleness, fragmentation, and poor onboarding. Manual periodic audits are expensive and inconsistent in coverage.

DreamCycle is an **autonomous knowledge-maintenance engine** that runs as an offline batch process. Through an LLM-driven ReAct reasoning loop, it periodically inspects, deduplicates, cleans up, consolidates, and onboarding-checks the team memories stored in OpenViking namespaces.

Its notion of "evolution" is: **the LLM discovers knowledge decay on its own and fixes it directly through the OpenViking filesystem API**, backed by layered write guards for quality. DreamCycle maintains memory only — not executable skill bundles — and provides no version archiving, rollback, A/B validation, or HTTP endpoints; those belong to the skill evolution pipeline (see [teamEvolver](https://github.com/leoriczhang/teamEvolver)).

---

## Design Constraints

| Constraint | Strategy |
| --- | --- |
| No destructive operations | Deletion is replaced by archiving (`_archived/`), essentially a path move |
| Prefer updates over creation | Write guard requires `target_uri` (update) or `allow_create_reason` (create needs a reason) |
| Dedup before create | new docs are checked by embedding semantic similarity; a hit is blocked with a `target_uri` to update instead |
| Never block collaboration | Runs only inside a configured time window (default 0:00–6:00); not a persistent service |
| No maintenance footprint | Output is sanitized to strip the maintenance project name; diagnostics go to local reports, not the team space |

---

## Maintenance Jobs

One maintenance round runs the following jobs in ascending `priority` order:

| Priority | Job | Purpose |
| --- | --- | --- |
| 10 | `team_overview` | Maintain the team member list, roles, and active project summary (foundational, runs first) |
| 20 | `deduplication` | Find and merge duplicate or highly similar team memories |
| 30 | `cleanup` | Archive stale or outdated team memories |
| 40 | `onboarding_check` | Verify the team space is discoverable and useful for new members |
| 50 | `consolidate` | Distill common patterns across peer memories into de-identified team memory (opportunistic, runs last) |

Use `--jobs` to run only a subset, e.g. `dreamcycle --once --jobs team_overview,deduplication`.

---

## Architecture

<div align="center">
  <img src="docs/assets/maintenance-loop.png" width="860" alt="DreamCycle maintenance loop: time window → scheduler → jobs → ReAct → OpenViking">
</div>

In one line: **the window opens → the scheduler queues jobs by priority → the ReAct engine reasons and calls tools → it reads/writes OpenViking team memory**.

- **Scheduler**: runs only inside the time window, drives jobs by priority, persists each round to `state.json`.
- **ReAct engine**: plan + tool loop until done or `max_turns`; completion is anchored to real writes, not self-report.
- **Viking tools**: reads may cross users; writes/archives are limited to the user's own memory and never touch resources / skills / sessions.

---

## Installation

```bash
git clone https://github.com/leoriczhang/dreamcycle.git
cd dreamcycle
python -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e .
```

Dependencies are only `httpx` / `pydantic` / `pydantic-settings` / `python-dotenv` — no heavy runtime.

---

## Configuration

Copy `.env.example` to `.env` (or `~/.dreamcycle/.env`) and fill in what you need. All configuration is injected via environment variables; identity is never hard-coded:

```bash
cp .env.example .env
```

Key variables:

| Variable | Description |
| --- | --- |
| `OPENVIKING_ENDPOINT` | OpenViking service URL |
| `OPENVIKING_API_KEY` | Team key, the only write target; account / user are parsed from it when left empty |
| `OPENVIKING_SOURCE_API_KEYS` | JSON array of personal keys, used only as read sources |
| `OPENVIKING_CUSTOMER_ID` | Optional; setting a single peer narrows maintenance to that peer's memories |
| `DREAMCYCLE_LLM_BASE_URL` / `DREAMCYCLE_LLM_API_KEY` / `DREAMCYCLE_MODEL` | Direct LLM connection |
| `DREAMCYCLE_START_HOUR` / `DREAMCYCLE_END_HOUR` | Active time window (default 0–6) |
| `DREAMCYCLE_ROUNDS` / `DREAMCYCLE_ROUND_INTERVAL` | Rounds per window and interval in minutes |
| `DREAMCYCLE_MAX_TURNS` / `DREAMCYCLE_MAX_ERRORS` | Max LLM turns per job and consecutive-error limit |

Do not commit real keys; `.env` is in `.gitignore`, and only the `.env.example` template is tracked.

---

## Command Line

```bash
dreamcycle --once      # Run one round now (default)
dreamcycle --daemon    # Run as a daemon, active only inside the window
dreamcycle --status    # Show state and recent history
dreamcycle --dry-run   # Plan only, preview each job's tasks
dreamcycle --reset     # Clear local state (state.json / logs / reports)
dreamcycle --reset --remote   # Also clear the remote team space
dreamcycle --reset --dry-run  # Preview what would be cleared

dreamcycle --once --jobs team_overview,deduplication  # Run specific jobs only
dreamcycle --env-file /path/to/.env                   # Use a specific env file
```

You can also use `./run.sh` at the repo root; it activates the venv, loads `.env`, and forwards arguments to `python -m dreamcycle`.

---

## Personal Sources and Team Target

DreamCycle uses a "multiple personal sources + single team target" read/write model:

<div align="center">
  <img src="docs/assets/sources-to-team.png" width="820" alt="Multiple personal spaces read-only, distilled and de-identified into one team space">
</div>

- **Personal keys (`OPENVIKING_SOURCE_API_KEYS`)** are read-only: common patterns across personal spaces are searched, distilled, and de-identified.
- The **team key (`OPENVIKING_API_KEY`)** is the only write target: archives/updates bind to it, so personal preferences never become team SOPs directly.
- Search supports the `all` scope across the team target and every personal source; the team key can never write to a personal space.

---

## Relationship with teamEvolver

DreamCycle is a standalone, runnable engine. [teamEvolver](https://github.com/leoriczhang/teamEvolver) ships an **optional** DreamCycle integration layer that implements no maintenance logic itself and only:

- injects OpenViking / LLM environment variables from teamEvolver's sharing config;
- starts `dreamcycle --daemon` or triggers `dreamcycle --once` on demand;
- exposes `/trigger-dreamcycle` and `/trigger-dreamcycle/status`.

That integration is disabled by default in teamEvolver and requires explicit opt-in plus a runnable `dreamcycle` on the host. The two can also be used entirely independently — just configure `.env` and run this project's CLI.

---

## Project Layout

```text
dreamcycle/
├── dreamcycle/
│   ├── __main__.py       # CLI entry
│   ├── config.py         # env / .env configuration
│   ├── scheduler.py      # time-window scheduling and cycle state
│   ├── jobs/             # the 5 maintenance jobs
│   ├── react/            # ReAct engine (planner / memory / engine)
│   ├── tools/            # OpenViking tools and write guards
│   └── reset.py          # local / remote state reset
├── docs/
│   └── dreamcycle_technical_report.md   # technical report
├── tests/
├── .env.example
├── run.sh
└── pyproject.toml
```

For the full architecture, execution model, and write-control mechanism, see [docs/dreamcycle_technical_report.md](./docs/dreamcycle_technical_report.md).

---

## Development

```bash
python -m pip install -e .
python -m pytest -q
```

---

## License

MIT
