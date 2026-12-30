CREATE TABLE spans (
  id         text PRIMARY KEY,
  trace_id   text NOT NULL,
  parent_id  text,
  case_id    integer,
  name       text NOT NULL,
  started_at timestamptz NOT NULL,
  ended_at   timestamptz NOT NULL,
  status     text NOT NULL,
  data       jsonb NOT NULL
);
CREATE INDEX ON spans (trace_id);
CREATE INDEX ON spans (case_id) WHERE case_id IS NOT NULL;

CREATE TABLE eval_runs (
  id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at      timestamptz NOT NULL DEFAULT now(),
  model   text NOT NULL,
  mode    text NOT NULL CHECK (mode IN ('team', 'solo')),
  results jsonb NOT NULL
);
