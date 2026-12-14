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
