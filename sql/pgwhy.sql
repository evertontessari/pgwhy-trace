CREATE SCHEMA IF NOT EXISTS pgwhy;

CREATE SEQUENCE IF NOT EXISTS pgwhy.event_id_seq AS bigint;

CREATE TABLE IF NOT EXISTS pgwhy.settings (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    retention interval NOT NULL DEFAULT interval '90 days',
    capture_query boolean NOT NULL DEFAULT true
);

INSERT INTO pgwhy.settings (singleton)
VALUES (true)
ON CONFLICT (singleton) DO NOTHING;

CREATE TABLE IF NOT EXISTS pgwhy.masked_columns (
    table_oid oid NOT NULL,
    column_name name NOT NULL,
    PRIMARY KEY (table_oid, column_name)
);

CREATE TABLE IF NOT EXISTS pgwhy.events (
    event_id bigint PRIMARY KEY DEFAULT nextval('pgwhy.event_id_seq'),
    parent_event_id bigint,
    transaction_id xid8 NOT NULL,
    table_oid oid NOT NULL,
    schema_name name NOT NULL,
    table_name name NOT NULL,
    operation text NOT NULL CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    old_key jsonb,
    new_key jsonb,
    old_data jsonb,
    new_data jsonb,
    database_user name NOT NULL,
    session_login name NOT NULL,
    application_name text,
    query_text text,
    trigger_depth integer NOT NULL,
    trigger_context jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    transaction_started_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    CONSTRAINT events_parent_fk
        FOREIGN KEY (parent_event_id)
        REFERENCES pgwhy.events (event_id)
        ON DELETE SET NULL
        DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX IF NOT EXISTS events_lookup_idx
    ON pgwhy.events (table_oid, occurred_at DESC);
CREATE INDEX IF NOT EXISTS events_old_key_idx
    ON pgwhy.events USING gin (old_key);
CREATE INDEX IF NOT EXISTS events_new_key_idx
    ON pgwhy.events USING gin (new_key);
CREATE INDEX IF NOT EXISTS events_parent_idx
    ON pgwhy.events (parent_event_id);
CREATE INDEX IF NOT EXISTS events_transaction_idx
    ON pgwhy.events (transaction_id);

CREATE OR REPLACE FUNCTION pgwhy.redact_row(p_table oid, p_row jsonb)
RETURNS jsonb
LANGUAGE sql
STABLE
SET search_path = pg_catalog, pgwhy
AS $$
    SELECT p_row - COALESCE(
        array_agg(m.column_name::text),
        ARRAY[]::text[]
    )
    FROM pgwhy.masked_columns AS m
    WHERE m.table_oid = p_table
$$;

CREATE OR REPLACE FUNCTION pgwhy.primary_key(p_table oid, p_row jsonb)
RETURNS jsonb
LANGUAGE sql
STABLE
SET search_path = pg_catalog, pgwhy
AS $$
    SELECT pgwhy.redact_row(
        p_table,
        COALESCE(
            (
                SELECT jsonb_object_agg(a.attname, p_row -> a.attname)
                FROM pg_index AS i
                CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
                JOIN pg_attribute AS a
                  ON a.attrelid = i.indrelid
                 AND a.attnum = k.attnum
                WHERE i.indrelid = p_table
                  AND i.indisprimary
                  AND k.ord <= i.indnkeyatts
            ),
            '{}'::jsonb
        )
    )
$$;

CREATE OR REPLACE FUNCTION pgwhy.context_open()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pgwhy
AS $$
DECLARE
    v_stack jsonb;
    v_entry jsonb;
    v_parent_id bigint;
    v_event_id bigint;
    v_depth integer;
    v_candidates jsonb;
BEGIN
    v_stack := COALESCE(
        NULLIF(current_setting('pgwhy.active_context', true), '')::jsonb,
        '[]'::jsonb
    );
    v_depth := pg_trigger_depth();

    IF jsonb_array_length(v_stack) > 0 THEN
        v_parent_id := (v_stack -> -1 ->> 'event_id')::bigint;
    END IF;

    v_event_id := nextval('pgwhy.event_id_seq');

    SELECT COALESCE(jsonb_agg(t.tgname ORDER BY t.tgname), '[]'::jsonb)
    INTO v_candidates
    FROM pg_trigger AS t
    WHERE t.tgrelid = TG_RELID
      AND NOT t.tgisinternal
      AND t.tgname NOT IN (
          '!pgwhy_open', '~pgwhy_capture'
      )
      AND (t.tgtype & 1) = 1
      AND CASE TG_OP
          WHEN 'INSERT' THEN (t.tgtype & 4) = 4
          WHEN 'DELETE' THEN (t.tgtype & 8) = 8
          WHEN 'UPDATE' THEN (t.tgtype & 16) = 16
          ELSE false
      END;

    v_entry := jsonb_build_object(
        'event_id', v_event_id,
        'parent_event_id', v_parent_id,
        'table_oid', TG_RELID,
        'schema_name', TG_TABLE_SCHEMA,
        'table_name', TG_TABLE_NAME,
        'operation', TG_OP,
        'trigger_depth', v_depth,
        'occurred_at', clock_timestamp(),
        'candidate_triggers', v_candidates,
        'old_key', CASE WHEN TG_OP = 'INSERT' THEN NULL
                        ELSE pgwhy.primary_key(TG_RELID, to_jsonb(OLD)) END,
        'new_key', CASE WHEN TG_OP = 'DELETE' THEN NULL
                        ELSE pgwhy.primary_key(TG_RELID, to_jsonb(NEW)) END
    );

    v_stack := v_stack || jsonb_build_array(v_entry);
    PERFORM set_config('pgwhy.active_context', v_stack::text, true);

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION pgwhy.capture_row()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pgwhy
AS $$
DECLARE
    v_stack jsonb;
    v_context jsonb;
    v_event_id bigint;
    v_parent_id bigint;
    v_old jsonb;
    v_new jsonb;
    v_query text;
    v_capture_query boolean;
BEGIN
    v_stack := NULLIF(current_setting('pgwhy.active_context', true), '')::jsonb;
    IF v_stack IS NULL OR jsonb_array_length(v_stack) = 0 THEN
        RAISE EXCEPTION 'pgwhy trigger context is missing for %.%', TG_TABLE_SCHEMA, TG_TABLE_NAME;
    END IF;

    v_context := v_stack -> -1;
    v_event_id := (v_context ->> 'event_id')::bigint;
    v_parent_id := NULLIF(v_context ->> 'parent_event_id', '')::bigint;

    IF TG_OP <> 'INSERT' THEN
        v_old := to_jsonb(OLD);
        v_old := pgwhy.redact_row(TG_RELID, v_old);
    END IF;
    IF TG_OP <> 'DELETE' THEN
        v_new := to_jsonb(NEW);
        v_new := pgwhy.redact_row(TG_RELID, v_new);
    END IF;

    SELECT s.capture_query INTO STRICT v_capture_query
    FROM pgwhy.settings AS s
    WHERE s.singleton;

    IF v_capture_query THEN
        v_query := current_query();
    END IF;

    INSERT INTO pgwhy.events (
        event_id,
        parent_event_id,
        transaction_id,
        table_oid,
        schema_name,
        table_name,
        operation,
        old_key,
        new_key,
        old_data,
        new_data,
        database_user,
        session_login,
        application_name,
        query_text,
        trigger_depth,
        trigger_context,
        occurred_at
    )
    VALUES (
        v_event_id,
        v_parent_id,
        pg_current_xact_id(),
        TG_RELID,
        TG_TABLE_SCHEMA,
        TG_TABLE_NAME,
        TG_OP,
        CASE WHEN v_context -> 'old_key' = 'null'::jsonb THEN NULL
             ELSE v_context -> 'old_key' END,
        CASE WHEN v_context -> 'new_key' = 'null'::jsonb THEN NULL
             ELSE v_context -> 'new_key' END,
        v_old,
        v_new,
        CASE
            WHEN current_setting('role', true) IS NULL
              OR current_setting('role', true) = 'none'
            THEN session_user
            ELSE current_setting('role', true)::name
        END,
        session_user,
        current_setting('application_name', true),
        v_query,
        (v_context ->> 'trigger_depth')::integer,
        v_stack,
        (v_context ->> 'occurred_at')::timestamptz
    );

    v_stack := v_stack - (jsonb_array_length(v_stack) - 1);
    PERFORM set_config('pgwhy.active_context', v_stack::text, true);

    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION pgwhy.enable_table(p_table regclass)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, pgwhy
AS $$
DECLARE
    v_oid oid := p_table::oid;
BEGIN
    IF v_oid = 'pgwhy.events'::regclass::oid
       OR (SELECT n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE c.oid = v_oid) = 'pgwhy' THEN
        RAISE EXCEPTION 'pgwhy cannot audit its own schema';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_index WHERE indrelid = v_oid AND indisprimary
    ) THEN
        RAISE EXCEPTION 'pgwhy requires a primary key on %', p_table;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_trigger AS t
        WHERE t.tgrelid = v_oid
          AND (
              (
                  t.tgname = '!pgwhy_open'
                  AND t.tgfoid <> 'pgwhy.context_open()'::regprocedure
              )
              OR (
                  t.tgname = '~pgwhy_capture'
                  AND t.tgfoid <> 'pgwhy.capture_row()'::regprocedure
              )
          )
    ) THEN
        RAISE EXCEPTION 'reserved pgwhy trigger name already exists on %', p_table;
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_trigger AS t
        WHERE t.tgrelid = v_oid
          AND t.tgname NOT IN ('!pgwhy_open', '~pgwhy_capture')
          AND (t.tgtype & 1) = 1
          AND (t.tgtype & 2) = 0
          AND (
              t.tgname < '!pgwhy_open'
              OR t.tgname > '~pgwhy_capture'
          )
    ) THEN
        RAISE EXCEPTION
            'trigger ordering on % prevents reliable pgwhy context; rename conflicting row triggers before enabling',
            p_table;
    END IF;

    EXECUTE format('DROP TRIGGER IF EXISTS %I ON %s', '!pgwhy_open', p_table);
    EXECUTE format('DROP TRIGGER IF EXISTS %I ON %s', '~pgwhy_capture', p_table);
    EXECUTE format(
        'CREATE TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON %s '
        'FOR EACH ROW EXECUTE FUNCTION pgwhy.context_open()',
        '!pgwhy_open',
        p_table
    );
    EXECUTE format(
        'CREATE TRIGGER %I AFTER INSERT OR UPDATE OR DELETE ON %s '
        'FOR EACH ROW EXECUTE FUNCTION pgwhy.capture_row()',
        '~pgwhy_capture',
        p_table
    );
END;
$$;

CREATE OR REPLACE FUNCTION pgwhy.mask_column(p_table regclass, p_column name)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, pgwhy
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute
        WHERE attrelid = p_table::oid
          AND attname = p_column
          AND attnum > 0
          AND NOT attisdropped
    ) THEN
        RAISE EXCEPTION 'column % does not exist on %', p_column, p_table;
    END IF;

    INSERT INTO pgwhy.masked_columns (table_oid, column_name)
    VALUES (p_table::oid, p_column)
    ON CONFLICT DO NOTHING;
END;
$$;

CREATE OR REPLACE FUNCTION pgwhy.unmask_column(p_table regclass, p_column name)
RETURNS void
LANGUAGE sql
SET search_path = pg_catalog, pgwhy
AS $$
    DELETE FROM pgwhy.masked_columns
    WHERE table_oid = p_table::oid
      AND column_name = p_column
$$;

CREATE OR REPLACE FUNCTION pgwhy.set_retention(p_retention interval)
RETURNS void
LANGUAGE plpgsql
SET search_path = pg_catalog, pgwhy
AS $$
BEGIN
    IF p_retention <= interval '0 seconds' THEN
        RAISE EXCEPTION 'retention must be greater than zero';
    END IF;
    UPDATE pgwhy.settings
    SET retention = p_retention
    WHERE singleton;
END;
$$;

CREATE OR REPLACE FUNCTION pgwhy.purge()
RETURNS bigint
LANGUAGE plpgsql
SET search_path = pg_catalog, pgwhy
AS $$
DECLARE
    v_deleted bigint;
    v_retention interval;
BEGIN
    SELECT retention INTO STRICT v_retention
    FROM pgwhy.settings
    WHERE singleton;

    DELETE FROM pgwhy.events
    WHERE occurred_at < clock_timestamp() - v_retention;
    GET DIAGNOSTICS v_deleted = ROW_COUNT;
    RETURN v_deleted;
END;
$$;

REVOKE ALL ON SCHEMA pgwhy FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA pgwhy FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA pgwhy FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA pgwhy FROM PUBLIC;
