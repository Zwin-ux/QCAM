-- Apply once to a dedicated database with the Neon Data API and managed Auth.
-- The Data API verifies the token. An email or a chat account is never an owner.
BEGIN;

CREATE SCHEMA create_private;
REVOKE ALL ON SCHEMA create_private FROM PUBLIC, authenticated, anonymous;

-- Accept the complete mm record emitted by Create, Discord and the MCP widget.
-- No prompt, file path, model binary or arbitrary JSON fields.
CREATE FUNCTION create_private.valid_part(p jsonb) RETURNS boolean
LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
DECLARE
    family text := p->>'kind';
    keys text[];
    field text;
    v numeric;
    t numeric;
    d numeric;
    x numeric;
    y numeric;
    l numeric;
    w numeric;
    r numeric;
    a numeric;
    b numeric;
    n numeric;
    gap numeric;
    eps constant numeric := 0.000000001;
BEGIN
    IF jsonb_typeof(p) <> 'object' OR p->>'units' IS DISTINCT FROM 'mm' THEN
        RETURN false;
    END IF;
    CASE family
        WHEN 'plate' THEN
            keys := ARRAY['length','width','thickness','corner_radius','hole_diameter',
                          'inset_x','inset_y','slot_length','slot_width'];
        WHEN 'flange' THEN
            keys := ARRAY['diameter','thickness','bore_diameter','bolt_circle','bolt_count','hole_diameter'];
        WHEN 'angle' THEN
            keys := ARRAY['length','width','height','thickness','hole_diameter','inset_x'];
        ELSE RETURN false;
    END CASE;
    IF (p - keys - 'units' - 'kind') <> '{}'::jsonb THEN RETURN false; END IF;
    FOREACH field IN ARRAY keys LOOP
        IF jsonb_typeof(p->field) IS DISTINCT FROM 'number' THEN RETURN false; END IF;
        v := (p->>field)::numeric;
        IF v < 0 OR v > 500 OR v <> round(v, 9) THEN RETURN false; END IF;
    END LOOP;
    t := (p->>'thickness')::numeric;
    IF t < 1 THEN RETURN false; END IF;
    d := (p->>'hole_diameter')::numeric;
    IF family = 'flange' THEN
        l := (p->>'diameter')::numeric;
        r := (p->>'bore_diameter')::numeric;
        a := (p->>'bolt_circle')::numeric;
        n := (p->>'bolt_count')::numeric;
        IF l < 1 OR (r > 0 AND r < 1) OR l + eps < r + 1 OR scale(n) <> 0 THEN RETURN false; END IF;
        IF n = 0 THEN RETURN a = 0 AND d = 0; END IF;
        RETURN n BETWEEN 3 AND 16 AND d >= 1 AND a > 0
            AND l + eps >= a + d + 1 AND (r = 0 OR a + eps >= r + d + 1)
            AND a * sin(pi() / n::float8) + eps >= d + 0.5;
    END IF;
    x := (p->>'inset_x')::numeric;
    l := (p->>'length')::numeric;
    w := (p->>'width')::numeric;
    IF family = 'angle' THEN
        gap := least(w, (p->>'height')::numeric) - t;
        RETURN l >= 1 AND gap + eps >= 1 AND (
            (d = 0 AND x = 0) OR
            (d >= 1 AND x + eps >= d / 2 + 0.5 AND gap + eps >= d + 1 AND l - 2*x + eps >= d + 0.5)
        );
    END IF;
    y := (p->>'inset_y')::numeric;
    r := (p->>'corner_radius')::numeric;
    IF (r > 0 AND r < 0.5) OR least(l,w) + eps < 2*r + 1 THEN RETURN false; END IF;
    IF d = 0 THEN
        IF x <> 0 OR y <> 0 THEN RETURN false; END IF;
    ELSIF d < 1 OR least(x,y) + eps < r + d/2 + 0.5 OR least(l-2*x,w-2*y) + eps < d + 0.5 THEN
        RETURN false;
    END IF;
    a := (p->>'slot_length')::numeric;
    b := (p->>'slot_width')::numeric;
    IF a = 0 AND b = 0 THEN RETURN true; END IF;
    IF b < 1 OR a + eps < b + 0.5 OR l/2 + eps < a/2 + 0.5 OR w/2 + eps < b/2 + 0.5 THEN
        RETURN false;
    END IF;
    gap := sqrt(greatest(0, l/2 - x - (a-b)/2)^2 + (w/2-y)^2);
    RETURN d = 0 OR gap + eps >= (b+d)/2 + 0.5;
END;
$$;

REVOKE ALL ON FUNCTION create_private.valid_part(jsonb) FROM PUBLIC, anonymous;
GRANT EXECUTE ON FUNCTION create_private.valid_part(jsonb) TO authenticated;

CREATE TABLE public.create_inbox (
    owner_id uuid NOT NULL REFERENCES neon_auth."user"(id) ON DELETE CASCADE,
    item_id uuid NOT NULL,
    slot smallint NOT NULL CHECK (slot BETWEEN 1 AND 100),
    part jsonb NOT NULL CHECK (octet_length(part::text) <= 1024 AND create_private.valid_part(part) IS TRUE),
    saved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_id, item_id),
    UNIQUE (owner_id, slot)
);

-- A slot bounds storage even under concurrent saves. No update or upsert rights.
REVOKE ALL ON public.create_inbox FROM PUBLIC, authenticated, anonymous;
GRANT SELECT, DELETE ON public.create_inbox TO authenticated;
GRANT INSERT (owner_id, item_id, slot, part) ON public.create_inbox TO authenticated;
ALTER TABLE public.create_inbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.create_inbox FORCE ROW LEVEL SECURITY;
CREATE POLICY inbox_read ON public.create_inbox FOR SELECT TO authenticated
    USING (owner_id = (SELECT auth.uid()));
CREATE POLICY inbox_save ON public.create_inbox FOR INSERT TO authenticated
    WITH CHECK (owner_id = (SELECT auth.uid()));
CREATE POLICY inbox_remove ON public.create_inbox FOR DELETE TO authenticated
    USING (owner_id = (SELECT auth.uid()));
COMMIT;
