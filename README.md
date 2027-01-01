# Millgraph

**Try it:** https://millgraph-demo.vercel.app (runs in your browser, nothing to install)

A desk for supply problems in a factory that makes aircraft parts. A supplier writes that a lot is bad. A team of AI agents finds out what it reaches and what can be done. Fixed rules check the proposal, a person decides, and only then does code change anything.

It's a personal practice project. The factory, its people and its data are invented.

## Run it

You need Docker Desktop.

```sh
docker compose up --build --wait   # then open http://localhost:4300
docker compose down                # stops it, and keeps the data
```

Be **Priya** and open the example "Bad heat". Then be **Tom** or **Nadia** to decide. It works without any AI model, because fixed rules can play every agent.

### With a real model

A model on your own computer, free (about 14 GB of memory, and one to three minutes a case):

```sh
ollama pull gpt-oss:20b
MILLGRAPH_MODEL=ollama:gpt-oss:20b docker compose up -d worker api
```

Or Claude, which is paid and which I haven't tested here:

```sh
# ant auth login works for ./dev.sh. The containers need a key.
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
MILLGRAPH_MODEL=anthropic:claude-opus-5-6 ./dev.sh
```

## The demo

The page at millgraph-demo.vercel.app needs no server. Millgraph's own Python runs inside it with [Pyodide](https://pyodide.org): the API, the worker, the team, the policy and the changes. Your cases stay in your page, and a reload starts over.

| In the full system | In the demo |
|---|---|
| PostgreSQL | PostgreSQL too, compiled for the browser (PGlite), with the same migrations |
| LangGraph, with MCP and A2A between the services | `web/demo/python/`: the same steps and the same tool checks, called directly |
| An AI model, or the fixed rules | The fixed rules |
| The graph is built when the services start | The same graph, built when the page is made |

`npm run test:demo` runs all 15 cases in the demo and expects the same result as the full system gives.

```sh
cd web && npm run build:demo   # the page is then in web/dist
```

## What's inside

```mermaid
flowchart LR
  notice[Notice] --> intake --> lead
  lead --> specialists[impact, quality, sourcing, scheduling] --> lead
  lead --> writer --> policy{{Fixed rules}}
  policy -- refused, with reasons --> writer
  policy --> person((A person)) --> code[Code carries it out]
  specialists -- MCP, read only --> graph[(Knowledge graph)]
  specialists -- A2A --> partner[Another company's agent]
```

| Where | What it is |
|---|---|
| `data/` | What three systems of the factory know |
| `services/millgraph/build.py`, `ontology.ttl`, `shapes.ttl` | The knowledge graph: read, validate, infer, publish |
| `facts.py`, `documents.py` | The questions to the graph, and search that starts in it |
| `tools_server.py`, `partner.py` | Tools over MCP with a key for each agent, and a partner's agent over A2A |
| `agent.py`, `team.py`, `rules.py` | One agent's loop, the team in LangGraph, and the fixed rules as baseline |
| `policy.py` | The rules that no agent can talk around |
| `worker.py`, `actions.py`, `memory.py` | Cases that survive a crash, changes that happen once, and what people said before |
| `evals.py`, `scenarios.json` | 15 cases with answers worked out by hand |
| `web/` | The page where people decide |

Read next: [how it works, what it costs, and its limits](docs/design.md).

## Work on it

You need uv and Node 24 as well.

```sh
./dev.sh                                               # http://localhost:4301
cd services && uv run pytest -q                        # needs: docker compose up -d --wait postgres
cd services && uv run python -m millgraph.evals        # 15 cases with the fixed rules
cd web && npm test
python3 scripts/smoke.py                               # checks the running containers from outside
```

Every password here is for practice on this computer.
