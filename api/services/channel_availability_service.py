import json

from sqlalchemy import text

from constants import BIN_PICKABLE, BIN_PICKABLE_STAGING


def _coerce_scope(sku_scope):
    if not sku_scope:
        return None, None, None
    if isinstance(sku_scope, str):
        sku_scope = json.loads(sku_scope)

    def _clean(key):
        vals = sku_scope.get(key)
        return list(vals) if vals else None

    return _clean("skus"), _clean("categories"), _clean("warehouse_ids")


def recompute_channel(db, channel_id, sku_scope, *, item_ids=None):
    skus, categories, warehouse_ids = _coerce_scope(sku_scope)

    params = {
        "cid": channel_id,
        "bp": BIN_PICKABLE,
        "bps": BIN_PICKABLE_STAGING,
    }

    wh_clause = ""
    if warehouse_ids:
        wh_clause = "AND inv.warehouse_id = ANY(:wh_ids)"
        params["wh_ids"] = warehouse_ids

    item_clauses = []
    if skus:
        item_clauses.append("i.sku = ANY(:skus)")
        params["skus"] = skus
    if categories:
        item_clauses.append("i.category = ANY(:categories)")
        params["categories"] = categories
    scope_clause = ""
    if item_clauses:
        scope_clause = "AND (" + " OR ".join(item_clauses) + ")"

    target_clause = ""
    if item_ids is not None:
        target_clause = "AND i.item_id = ANY(:item_ids)"
        params["item_ids"] = list(item_ids)

    sql = f"""
        WITH pickable_inv AS (
            SELECT inv.item_id,
                   SUM(GREATEST(inv.quantity_on_hand - inv.quantity_allocated, 0)) AS qty
              FROM inventory inv
              JOIN bins b ON b.bin_id = inv.bin_id
             WHERE b.bin_type IN (:bp, :bps)
               {wh_clause}
             GROUP BY inv.item_id
        ),
        computed AS (
            SELECT i.item_id,
                   COALESCE(pi.qty, 0)::int AS qty
              FROM items i
              LEFT JOIN pickable_inv pi ON pi.item_id = i.item_id
             WHERE i.is_active = TRUE
               {scope_clause}
               {target_clause}
        ),
        changed AS (
            SELECT c.item_id, c.qty
              FROM computed c
              LEFT JOIN channel_availability ca
                     ON ca.channel_id = :cid AND ca.item_id = c.item_id
             WHERE ca.item_id IS NULL
                OR ca.available_qty IS DISTINCT FROM c.qty
        )
        INSERT INTO channel_availability (
            channel_id, item_id, available_qty,
            current_version, last_version, updated_at
        )
        SELECT :cid, ch.item_id, ch.qty,
               nextval('channel_availability_version_seq'), 0, NOW()
          FROM changed ch
        ON CONFLICT (channel_id, item_id) DO UPDATE
           SET available_qty   = EXCLUDED.available_qty,
               current_version = nextval('channel_availability_version_seq'),
               attempt_count   = 0,
               next_attempt_at = NULL,
               dlq             = FALSE,
               last_error      = NULL,
               updated_at      = NOW()
    """
    return db.execute(text(sql), params).rowcount


def recompute_active_channels(db, *, item_ids=None):
    channels = db.execute(
        text("SELECT channel_id, sku_scope FROM channels WHERE status = 'active'")
    ).fetchall()
    return {
        ch.channel_id: recompute_channel(
            db, ch.channel_id, ch.sku_scope, item_ids=item_ids
        )
        for ch in channels
    }
