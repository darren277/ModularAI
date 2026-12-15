CREATE TABLE IF NOT EXISTS items (
    workspace_id text NOT NULL,
    id uuid NOT NULL,
    event jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','selected','deferred')),
    score double precision,
    PRIMARY KEY (workspace_id,id)
);
CREATE INDEX IF NOT EXISTS recent_items ON items(workspace_id,created_at DESC);
CREATE TABLE IF NOT EXISTS outbox (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    topic text NOT NULL,
    event jsonb NOT NULL,
    sent_at timestamptz
);
CREATE INDEX IF NOT EXISTS unsent ON outbox(seq) WHERE sent_at IS NULL;

-- One terminal report per plan. Count only explicit, eligible observations.
CREATE TABLE IF NOT EXISTS episode_outcomes (
    workspace_id text NOT NULL,
    plan_id uuid NOT NULL,
    outcome_id uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    cohort text,
    effect text NOT NULL,
    cause text,
    action text,
    effective boolean,
    PRIMARY KEY (workspace_id, plan_id),
    UNIQUE (workspace_id, outcome_id),
    FOREIGN KEY (workspace_id, plan_id) REFERENCES items(workspace_id, id),
    FOREIGN KEY (workspace_id, outcome_id) REFERENCES items(workspace_id, id)
);
CREATE INDEX IF NOT EXISTS episode_history ON episode_outcomes
    (workspace_id, cohort, effect, cause, action, recorded_at)
    WHERE effective IS NOT NULL;

-- Mutable pointer to the latest immutable goal.v1 revision.
CREATE TABLE IF NOT EXISTS goals (
    workspace_id text NOT NULL,
    goal_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    effect text NOT NULL,
    PRIMARY KEY (workspace_id, goal_id),
    FOREIGN KEY (workspace_id, revision_id) REFERENCES items(workspace_id, id)
);
CREATE INDEX IF NOT EXISTS goal_effect ON goals(workspace_id, effect);
ALTER TABLE items ADD COLUMN IF NOT EXISTS attention jsonb;

CREATE TABLE IF NOT EXISTS evidence_sources (
    workspace_id text NOT NULL,
    id uuid NOT NULL,
    offer jsonb NOT NULL,
    PRIMARY KEY(workspace_id,id)
);
CREATE TABLE IF NOT EXISTS investigations (
    workspace_id text NOT NULL,
    goal_id uuid NOT NULL,
    report_id uuid NOT NULL,
    PRIMARY KEY(workspace_id,goal_id),
    FOREIGN KEY(workspace_id,goal_id) REFERENCES goals(workspace_id,goal_id),
    FOREIGN KEY(workspace_id,report_id) REFERENCES items(workspace_id,id)
);

-- One prospective forecast per logical acquisition attempt.
CREATE TABLE IF NOT EXISTS meta_attempts (
    workspace_id text NOT NULL,
    attempt_id uuid NOT NULL,
    goal_id uuid NOT NULL,
    child_id uuid NOT NULL,
    report_id uuid NOT NULL,
    fact_id uuid NOT NULL,
    reflection_id uuid NOT NULL,
    belief_id uuid NOT NULL,
    forecast jsonb NOT NULL,
    forecast_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    hit boolean,
    review_id uuid,
    PRIMARY KEY(workspace_id,attempt_id),
    FOREIGN KEY(workspace_id,goal_id) REFERENCES goals(workspace_id,goal_id),
    FOREIGN KEY(workspace_id,child_id) REFERENCES goals(workspace_id,goal_id)
);
CREATE INDEX IF NOT EXISTS meta_by_goal ON meta_attempts(workspace_id,goal_id);
ALTER TABLE meta_attempts ADD COLUMN IF NOT EXISTS disposition text;

CREATE TABLE IF NOT EXISTS conversation_turns (
    workspace_id text NOT NULL,
    conversation_id text NOT NULL,
    request_id uuid NOT NULL,
    revision bigint NOT NULL,
    question jsonb NOT NULL,
    focus jsonb NOT NULL,
    result jsonb NOT NULL,
    pending boolean NOT NULL,
    PRIMARY KEY(workspace_id, request_id),
    UNIQUE(workspace_id, conversation_id, revision)
);
