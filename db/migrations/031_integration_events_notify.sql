BEGIN;

CREATE OR REPLACE FUNCTION notify_integration_event_visible()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.visible_at IS NOT NULL AND OLD.visible_at IS NULL THEN
        PERFORM pg_notify('integration_events_visible', NEW.event_id::text);
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS tr_integration_events_notify ON integration_events;
CREATE TRIGGER tr_integration_events_notify
    AFTER UPDATE OF visible_at ON integration_events
    FOR EACH ROW
    EXECUTE FUNCTION notify_integration_event_visible();

COMMIT;
