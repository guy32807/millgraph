# Working on Millgraph

A desk for supply problems in a factory. Agents propose, fixed rules check, a person approves, code changes things.
Read `docs/design.md` before you change how the parts work together.

## Commands
Run these in `services/` (the case tests need `docker compose up -d --wait postgres`):
- `uv run pytest -q` and `uv run ruff check . && uv run ruff format .` and `uv run pyright`
- `uv run python -m millgraph.evals --at-least 0.8` for the fixed rules. Add `--model ollama:gpt-oss:20b` for a real model:
  one to three minutes a case, so use `--only "bad heat"` while you work.

In `web/`: `npm test` and `npm run build`. The whole system: `docker compose up --build --wait`, then `python3 scripts/smoke.py`.

## Rules that must stay true
- No agent has a tool that changes anything. Changes go through `actions.apply`, after a person's yes.
- `policy.py` never calls a model, and never trusts a proposal, a quote or a notice. When an evaluation finds a wrong
  proposal, ask first whether the policy could have refused it.
- A new tool needs an entry in `MAY_USE`, and only for the agents that need it.
- Ids go into SPARQL only through `check_id`.
- A node of the team that calls `interrupt` starts again from its first line, so nothing before it may change anything.
- `lessons` holds only what people said, never what a model concluded.
- Expected answers in `scenarios.json` are worked out by hand. Never copy them from the program's output.
- A changed prompt or model needs an evaluation run before and after. One case that went well proves nothing.
