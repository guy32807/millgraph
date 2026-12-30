CREATE TABLE cases (
  id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  title       text NOT NULL CHECK (length(title) BETWEEN 3 AND 120),
  notice      text NOT NULL CHECK (length(notice) BETWEEN 10 AND 5000),
  opened_by   text NOT NULL,
  opened_at   timestamptz NOT NULL DEFAULT now(),
  status      text NOT NULL DEFAULT 'queued'
              CHECK (status IN ('queued', 'working', 'question', 'approval', 'done', 'rejected', 'handed_over', 'failed')),
  model       text NOT NULL DEFAULT '',
  -- What the case waits for, and the answer. The id ties an answer to one pause, so it can't be used for the next one.
  pause_id    text,
  pause       jsonb,
  answer      jsonb,
  -- A worker borrows a case. If it dies, the loan ends, and another worker goes on from the last saved step.
  worker      text,
  lease_until timestamptz,
  attempts    integer NOT NULL DEFAULT 0,
  retry_at    timestamptz NOT NULL DEFAULT now(),
  tokens      integer NOT NULL DEFAULT 0,
  CHECK ((status IN ('question', 'approval')) = (pause_id IS NOT NULL AND answer IS NULL))
);
CREATE INDEX ON cases (retry_at) WHERE status IN ('queued', 'working');

CREATE TABLE events (
  id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  case_id integer NOT NULL REFERENCES cases,
  at      timestamptz NOT NULL DEFAULT clock_timestamp(),
  who     text NOT NULL,
  kind    text NOT NULL,
  text    text NOT NULL,
  data    jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON events (case_id, id);

-- What was really changed. The key makes it impossible to carry out one action of a case twice.
CREATE TABLE actions (
  id      integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  case_id integer NOT NULL REFERENCES cases,
  n       integer NOT NULL,
  kind    text NOT NULL CHECK (kind IN ('hold_lot', 'use_lot', 'buy', 'move', 'tell_customer')),
  data    jsonb NOT NULL,
  done_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (case_id, n)
);

-- What people decided before, for the next case about the same things.
CREATE TABLE lessons (
  case_id integer PRIMARY KEY REFERENCES cases,
  kind    text NOT NULL,
  about   text[] NOT NULL,
  text    text NOT NULL
);
CREATE INDEX ON lessons USING gin (about);
