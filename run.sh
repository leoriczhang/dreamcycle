#!/usr/bin/env bash
# DreamCycle launcher script
# Usage:
#   ./run.sh              — single round
#   ./run.sh --daemon     — overnight daemon
#   ./run.sh --status     — show state
#   ./run.sh --reset      — clear all local state (state.json, logs, reports)
#   ./run.sh --reset --remote  — clear local state + remote team space
#   ./run.sh --reset --dry-run — preview what would be cleared

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Auto-activate venv if present
if [ -d ".venv" ]; then
    source .venv/bin/activate
elif [ -d "../SkillClaw/.venv" ]; then
    source ../SkillClaw/.venv/bin/activate
fi

# Load env
if [ -f ".env" ]; then
    set -a
    source .env
    set +a
elif [ -f "$HOME/.dreamcycle/.env" ]; then
    set -a
    source "$HOME/.dreamcycle/.env"
    set +a
fi

exec python -m dreamcycle "$@"
