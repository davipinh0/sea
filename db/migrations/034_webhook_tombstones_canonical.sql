BEGIN;

ALTER TABLE webhook_subscriptions_tombstones
    ADD COLUMN IF NOT EXISTS delivery_url_canonical TEXT;

CREATE OR REPLACE FUNCTION pg_temp.canonicalize_delivery_url_for_backfill(url TEXT)
RETURNS TEXT LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    work TEXT := url;
    hash_pos INT;
    sep_pos INT;
    scheme TEXT;
    rest TEXT;
    slash_pos INT;
    qmark_pos INT;
    netloc_end INT;
    netloc TEXT;
    path_and_after TEXT;
    at_pos INT;
    userinfo TEXT;
    hostport TEXT;
    colon_pos INT;
    host_only TEXT;
    port_str TEXT;
BEGIN

    hash_pos := position('#' in work);
    IF hash_pos > 0 THEN
        work := substring(work from 1 for hash_pos - 1);
    END IF;

    sep_pos := position('://' in work);
    IF sep_pos = 0 THEN
        RETURN work;
    END IF;
    scheme := lower(substring(work from 1 for sep_pos - 1));
    rest := substring(work from sep_pos + 3);

    slash_pos := position('/' in rest);
    qmark_pos := position('?' in rest);
    IF slash_pos > 0 AND qmark_pos > 0 THEN
        netloc_end := least(slash_pos, qmark_pos);
    ELSIF slash_pos > 0 THEN
        netloc_end := slash_pos;
    ELSIF qmark_pos > 0 THEN
        netloc_end := qmark_pos;
    ELSE
        netloc_end := 0;
    END IF;

    IF netloc_end = 0 THEN
        netloc := rest;
        path_and_after := '';
    ELSE
        netloc := substring(rest from 1 for netloc_end - 1);
        path_and_after := substring(rest from netloc_end);
    END IF;

    at_pos := position('@' in netloc);
    IF at_pos > 0 THEN
        userinfo := substring(netloc from 1 for at_pos);
        hostport := substring(netloc from at_pos + 1);
    ELSE
        userinfo := '';
        hostport := netloc;
    END IF;

    hostport := lower(hostport);

    colon_pos := position(':' in hostport);
    IF colon_pos > 0 THEN
        host_only := substring(hostport from 1 for colon_pos - 1);
        port_str := substring(hostport from colon_pos + 1);
        IF (scheme = 'https' AND port_str = '443')
           OR (scheme = 'http' AND port_str = '80') THEN
            hostport := host_only;
        END IF;
    END IF;

    netloc := userinfo || hostport;

    IF path_and_after = '' THEN
        path_and_after := '/';
    ELSIF length(path_and_after) > 1
          AND right(path_and_after, 1) = '/'
          AND position('?' in path_and_after) = 0 THEN
        path_and_after := rtrim(path_and_after, '/');
        IF path_and_after = '' THEN
            path_and_after := '/';
        END IF;
    END IF;

    RETURN scheme || '://' || netloc || path_and_after;
END;
$$;

UPDATE webhook_subscriptions_tombstones
   SET delivery_url_canonical =
       pg_temp.canonicalize_delivery_url_for_backfill(delivery_url_at_delete)
 WHERE delivery_url_canonical IS NULL;

ALTER TABLE webhook_subscriptions_tombstones
    ALTER COLUMN delivery_url_canonical SET NOT NULL;

DROP INDEX IF EXISTS webhook_subscriptions_tombstones_url_unack;

CREATE INDEX webhook_subscriptions_tombstones_canonical_unack
    ON webhook_subscriptions_tombstones (delivery_url_canonical)
    WHERE acknowledged_at IS NULL;

COMMIT;
