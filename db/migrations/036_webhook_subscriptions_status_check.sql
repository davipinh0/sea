BEGIN;

UPDATE webhook_subscriptions
   SET status = 'paused',
       pause_reason = 'manual'
 WHERE status NOT IN ('active', 'paused', 'revoked');

UPDATE webhook_subscriptions
   SET pause_reason = NULL
 WHERE pause_reason IS NOT NULL
   AND pause_reason NOT IN (
       'manual', 'pending_ceiling', 'dlq_ceiling', 'malformed_filter'
   );

ALTER TABLE webhook_subscriptions
    ADD CONSTRAINT webhook_subscriptions_status_enum
        CHECK (status IN ('active', 'paused', 'revoked'));

ALTER TABLE webhook_subscriptions
    ADD CONSTRAINT webhook_subscriptions_pause_reason_enum
        CHECK (
            pause_reason IS NULL
            OR pause_reason IN (
                'manual',
                'pending_ceiling',
                'dlq_ceiling',
                'malformed_filter'
            )
        );

COMMIT;
