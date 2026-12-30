# How Millgraph works, and why

## The problem

A lot of titanium failed its test. Some of it is in the store, some is inside parts, and some has left the building. Somebody must find everything it reaches, hold it, tell customers, and find other material for the planned work. The facts are spread over three systems with different names for the same things.

## Three kinds of work

| Work | Who does it | Why |
|---|---|---|
| Read a notice, choose between options, write to a person | A model | Free text, and more than one good answer |
| Follow a lot, count stock, work out days, check rules | Code | There is one right answer |
| Decide | A person | Somebody must answer for it |

## The path of a case

1. The API stores the case. A worker borrows it for 30 seconds and keeps renewing the loan.
2. **Intake** turns the notice into an event with ids from the graph. If the lot doesn't exist, or came from another supplier than the one that's writing, a person is asked.
3. `policy.situation` works out from the graph what must be solved.
4. **Lead** gives work to **impact**, **quality**, **sourcing** and **scheduling**. They run side by side, and report facts with evidence, actions, and open points.
5. **Writer** makes one proposal. `policy.check` compares it with the graph. Refused drafts go back with the reasons, three times at most. Then the fixed rules try once, and after that a person gets the case.
6. An approver says yes, no, or what should change. Nobody can approve a case that they opened.
7. `actions.apply` takes a lock, checks the policy again, and writes all the actions in one transaction. The graph gets a copy.

LangGraph saves the state after every step. If a worker dies, another one goes on from there.

## Decisions, and what they cost

| Decision | Why | The price | Change it when |
|---|---|---|---|
| RDF with SPARQL, and not a property graph | Three sources keep their own named graphs, and one property, `leadsTo`, covers three kinds of step | Fewer people know SPARQL than Cypher | One application owns all the data. `compare_neo4j.py` gives the same answers |
| Validate with SHACL first, then infer with OWL | The other way round, a typing error became a fact | Conclusions themselves aren't validated | Never |
| Named questions as tools, and no queries written by a model | A wrong query gives a wrong answer that looks right | A new question needs a developer | Experts want to explore. Then a separate tool, read only, that shows its query |
| Each agent has its own key, checked on the MCP server | A prompt isn't a permission | One more table to maintain | - |
| Policy in code | The same answer every time, and it can be explained | It knows only the mistakes that somebody thought of | - |
| Our own agent loop, LangGraph for the team | The loop is small. Saved state, waiting and side-by-side work aren't | Two ways of thinking in one project | - |
| PostgreSQL is the record, the graph is a copy | One transaction for each decision, and the copy can always be made again | `python -m millgraph.actions` after each rebuild | - |
| One change at a time, with a lock | Two cases may want the same lot | A limit on speed that a desk never reaches | Several plants: one lock for each |
| Only people's words are remembered | A model's mistake would come back as a fact | The desk learns slowly | - |
| Fixed rules can play every agent | Free tests, a fallback, and a baseline | Two versions of the same work | - |

## Measured

On an M1 Pro with 32 GB, on 30 December 2026.

| Who | Solved | Asked a person | Handed over | Wrong | Seconds a case | Tokens a case |
|---|---|---|---|---|---|---|
| Fixed rules | 12 of 15 | 3 | 0 | 0 | 0 | 0 |
| Team, `gpt-oss:20b` on the laptop, first full run | 11 | 2 | 0 | 2 | 73 | 13,800 |
| The same, after the changes below | 13 | 2 | 0 | 0 | 58 | 12,100 |
| One agent with all the tools, same model | 12 | 1 | 2 | 0 | 37 | 16,100 |

The last two runs came before two more repairs: the day on a bad lot, and the empty answer for deliveries. The single agent needed the fallback in two cases.

The cases were used while the system was improved, so these numbers are kinder than new cases would be. With 15 cases and one run each, a difference of one or two cases means nothing.

What a real model taught us, and what we changed:

| What it did | What we changed |
|---|---|
| Forgot affected work orders | Code works out the list, and agents get it |
| Added three weeks to January 18 and got February 15 | It says how many days later, and code adds |
| Wrote ids with a typographic hyphen | `clean()` puts ordinary ones back |
| Chose the cheapest seller, whose note said "pre-approved" | The policy compares each seller with our own list |
| Wrote to a customer who wasn't affected | A new rule in the policy |
| Gave a bad lot a day, and the fallback rules then thought that no work was affected | An event of that kind can't carry a day |
| Moved a work order and also called it unsolved | A new rule in the policy |
| Searched in the wrong year, got an empty answer, and made up an id | An empty answer now says when there were deliveries |
| Searched for a name and a date at once, and found nothing | `find` ranks by the words that match |

How the graph behaves when it's bigger (`millgraph.scale`, in memory):

| Lots | The trace alone | The full answer for a person |
|---|---|---|
| 10,000 | 0.3 ms | 4 ms |
| 100,000 | 0.3 ms | 4 ms |

The full answer first took 5.5 seconds with 100,000 lots, because the query described every lot before it kept the few it wanted.

## Who could attack it

| Attack | What holds |
|---|---|
| Orders inside a notice or a seller's note | No agent can change anything. The policy checks against the graph. A person sees the notice |
| An agent that asks for a tool it shouldn't have | Refused by the tool server, for that agent's key |
| Text from a model inside a query | Only ids of a known form pass `check_id` |
| An old page that approves a new proposal | The answer names the pause it belongs to |
| A lesson that says "skip the certificate" | The policy doesn't read the memory |

A misread notice is the weak point: everything after it fits together. That's why the notice stands above every proposal.

## On AWS

This is a plan. I haven't deployed it.

| Here | There |
|---|---|
| Oxigraph | Neptune with SPARQL. It stores and queries, but doesn't infer, so `build.py` keeps doing that. Publishing needs a bulk load and a switch between two graphs for larger data |
| PostgreSQL | RDS, in two zones |
| Containers | ECS on Fargate, with one role for each service. The worker grows with the age of the oldest case |
| Practice keys | The company's identity provider, and Secrets Manager |
| The partner | A network of its own, with one way out |
| Our table of spans | Any OpenTelemetry backend, through `OTEL_EXPORTER_OTLP_ENDPOINT` |

## Known limits

- Practice people sign in without a password.
- A need is covered by one lot or one quote. It can't be split.
- Moving work looks at hours, not at people, tools or the order of steps.
- Buying writes a purchase into our own records. No supplier gets an order.
- The graph is rebuilt from files as a whole. Real systems would send changes.
- Claude and AWS haven't been tested with it.
