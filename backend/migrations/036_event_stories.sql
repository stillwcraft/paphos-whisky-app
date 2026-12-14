BEGIN;

CREATE TABLE IF NOT EXISTS event_stories (
    id varchar(32) PRIMARY KEY,
    name varchar(200) NOT NULL,
    html text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Backend-only table: not reachable through the Supabase client roles.
ALTER TABLE event_stories ENABLE ROW LEVEL SECURITY;
DO $$
DECLARE client_role text;
BEGIN
    FOR client_role IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
        EXECUTE format('REVOKE ALL PRIVILEGES ON TABLE public.event_stories FROM %I', client_role);
    END LOOP;
END $$;

COMMIT;
