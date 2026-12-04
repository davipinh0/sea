from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import UUID

from psycopg2.extras import Json
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from services.mapping_loader import (
    CrossSystemLookupMiss,
    MappingDocument,
    MappingRegistry,
    _resolve_jsonpath,
    apply as apply_mapping,
)


_LOG = logging.getLogger("services.inbound_service")


_FRAUD_COMPARE_FIELDS = (
    ("billing_address_line1",       "shipping_address_line1"),
    ("billing_address_line2",       "shipping_address_line2"),
    ("billing_address_city",        "shipping_address_city"),
    ("billing_address_state",       "shipping_address_state"),
    ("billing_address_postal_code", "shipping_address_postal_code"),
)


def _normalize_addr(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).strip().lower().split())


def _normalize_postal(value: Any) -> str:
    if value is None:
        return ""
    return "".join(c for c in str(value).lower() if c.isalnum())


def _addresses_diverge(payload: Dict[str, Any]) -> bool:
    for billing_key, shipping_key in _FRAUD_COMPARE_FIELDS:
        if billing_key.endswith("_postal_code"):
            b = _normalize_postal(payload.get(billing_key))
            s = _normalize_postal(payload.get(shipping_key))
        else:
            b = _normalize_addr(payload.get(billing_key))
            s = _normalize_addr(payload.get(shipping_key))
        if not b or not s:
            continue
        if b != s:
            return True
    return False


def _fraud_heuristic_enabled(db) -> bool:
    row = db.execute(
        text("SELECT value FROM app_settings "
             "WHERE key = 'fraud_review_billing_shipping'")
    ).fetchone()
    return bool(row) and str(row.value).lower() == "true"


@dataclass(frozen=True)
class _ResourceConfig:
    resource_key: str
    inbound_table: str
    canonical_table: str
    canonical_type: str
    has_canonical_id_col: bool
    has_updated_at_col: bool
    audit_entity_type: str


_CONFIGS: Dict[str, _ResourceConfig] = {
    "sales_orders": _ResourceConfig(
        resource_key="sales_orders",
        inbound_table="inbound_sales_orders",
        canonical_table="sales_orders",
        canonical_type="sales_order",
        has_canonical_id_col=False,
        has_updated_at_col=False,
        audit_entity_type="INBOUND_SALES_ORDER",
    ),
    "items": _ResourceConfig(
        resource_key="items",
        inbound_table="inbound_items",
        canonical_table="items",
        canonical_type="item",
        has_canonical_id_col=False,
        has_updated_at_col=True,
        audit_entity_type="INBOUND_ITEM",
    ),
    "customers": _ResourceConfig(
        resource_key="customers",
        inbound_table="inbound_customers",
        canonical_table="customers",
        canonical_type="customer",
        has_canonical_id_col=True,
        has_updated_at_col=True,
        audit_entity_type="INBOUND_CUSTOMER",
    ),
    "vendors": _ResourceConfig(
        resource_key="vendors",
        inbound_table="inbound_vendors",
        canonical_table="vendors",
        canonical_type="vendor",
        has_canonical_id_col=True,
        has_updated_at_col=True,
        audit_entity_type="INBOUND_VENDOR",
    ),
    "purchase_orders": _ResourceConfig(
        resource_key="purchase_orders",
        inbound_table="inbound_purchase_orders",
        canonical_table="purchase_orders",
        canonical_type="purchase_order",
        has_canonical_id_col=False,
        has_updated_at_col=False,
        audit_entity_type="INBOUND_PURCHASE_ORDER",
    ),
}


def get_config(resource_key: str) -> _ResourceConfig:
    cfg = _CONFIGS.get(resource_key)
    if cfg is None:
        raise KeyError(f"no inbound config for resource_key={resource_key!r}")
    return cfg


@dataclass
class HandlerOK:
    status_code: int
    body: Dict[str, Any]


@dataclass
class HandlerError:
    status_code: int
    body: Dict[str, Any]
    headers: Optional[Dict[str, str]] = None


HandlerResult = HandlerOK | HandlerError


def get_max_body_kb() -> int:
    return int(os.getenv("SEA_INBOUND_MAX_BODY_KB", "256"))


def _is_newer(strategy: str, server: str, incoming: str) -> bool:
    if strategy == "iso_timestamp":
        try:
            return datetime.fromisoformat(server) > datetime.fromisoformat(incoming)
        except ValueError:
            return server > incoming
    if strategy == "integer":
        try:
            return int(server) > int(incoming)
        except ValueError:
            return server > incoming
    return server > incoming


def _prefetch_line_lookups(db, document, resource_key, source_payload):
    rm = document.resources.get(resource_key)
    if rm is None or rm.line_items is None:
        return {}
    lookup_fields = [
        f for f in rm.line_items.fields if f.cross_system_lookup is not None
    ]
    if not lookup_fields:
        return {}
    blocks = _resolve_jsonpath(rm.line_items.source_path, source_payload) or []
    if not isinstance(blocks, list):
        blocks = [blocks]
    if not blocks:
        return {}

    groups: Dict[Tuple[str, str], set] = {}
    for block in blocks:
        for field in lookup_fields:
            source_id = _resolve_jsonpath(field.source_path, block)
            if source_id is None:
                continue
            cs = field.cross_system_lookup
            ss = cs.source_system or document.source_system
            groups.setdefault((ss, cs.source_type), set()).add(str(source_id))

    cache: Dict[Tuple[str, str, str], Optional[UUID]] = {}
    for (ss, st), sids in groups.items():
        found: Dict[str, UUID] = {}
        for row in db.execute(
            text(
                "SELECT source_id, canonical_id FROM cross_system_mappings "
                " WHERE source_system = :ss AND source_type = :st "
                "   AND source_id = ANY(:sids)"
            ),
            {"ss": ss, "st": st, "sids": list(sids)},
        ).fetchall():
            found[row.source_id] = row.canonical_id
        for sid in sids:
            cache[(ss, st, sid)] = found.get(sid)
    return cache


def handle_inbound(
    *,
    db,
    resource_key: str,
    body: Dict[str, Any],
    token: Dict[str, Any],
    registry: MappingRegistry,
    source_txn_id: Optional[uuid.UUID] = None,
) -> HandlerResult:
    cfg = get_config(resource_key)

    if body.get("mapping_overrides") is not None:
        return HandlerError(
            status_code=403,
            body={
                "error_kind": "mapping_overrides_not_supported_in_body",
                "detail": (
                    "Per-request mapping_overrides is not supported. Issue "
                    "a token with mapping_override=true and the desired "
                    "mapping_overrides JSONB; per-token static overrides "
                    "apply automatically. See docs/erp-integration.md."
                ),
            },
        )
    overrides = None
    if token.get("mapping_override") and token.get("mapping_overrides"):
        overrides = token["mapping_overrides"]

    source_system: str = token["source_system"]
    external_id: str = body["external_id"]
    external_version: str = body["external_version"]
    source_payload: Dict[str, Any] = body["source_payload"]
    token_id: int = token["token_id"]

    document = registry.for_source(source_system)
    if document is None:
        return HandlerError(
            status_code=503,
            body={"error_kind": "mapping_document_not_loaded",
                  "message": f"No mapping document loaded for source_system "
                             f"{source_system!r}. Restart required after "
                             f"placing the YAML at db/mappings/."},
        )

    locked = db.execute(
        text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"),
        {"k": f"{source_system}:{external_id}"},
    ).scalar()
    if not locked:
        return HandlerError(
            status_code=409,
            body={"error_kind": "lock_held",
                  "message": "Concurrent upsert in progress for this external_id; retry."},
            headers={"Retry-After": "1"},
        )

    existing = db.execute(
        text(
            f"SELECT inbound_id, canonical_id, received_at "
            f"  FROM {cfg.inbound_table} "
            f" WHERE source_system = :ss "
            f"   AND external_id = :eid "
            f"   AND external_version = :ev"
        ),
        {"ss": source_system, "eid": external_id, "ev": external_version},
    ).fetchone()
    if existing is not None:
        return HandlerOK(
            status_code=200,
            body={
                "inbound_id": existing.inbound_id,
                "canonical_id": str(existing.canonical_id),
                "canonical_type": cfg.canonical_type,
                "received_at": _iso(existing.received_at),
                "warning": _DRAFT_WARNING,
            },
        )

    current = db.execute(
        text(
            f"SELECT external_version, received_at "
            f"  FROM {cfg.inbound_table} "
            f" WHERE source_system = :ss "
            f"   AND external_id = :eid "
            f"   AND status = 'applied' "
            f" ORDER BY received_at DESC LIMIT 1"
        ),
        {"ss": source_system, "eid": external_id},
    ).fetchone()
    if current is not None and _is_newer(
        document.version_compare, current.external_version, external_version,
    ):
        return HandlerError(
            status_code=409,
            body={
                "error_kind": "stale_version",
                "current_version": current.external_version,
                "current_received_at": _iso(current.received_at),
                "message": "A newer version exists for this external_id; "
                           "refetch and retry if needed.",
            },
        )

    _line_lookup_cache = _prefetch_line_lookups(
        db, document, resource_key, source_payload,
    )

    def _lookup(ss: str, st: str, sid: str) -> Optional[UUID]:
        key = (ss, st, sid)
        if key in _line_lookup_cache:
            return _line_lookup_cache[key]
        row = db.execute(
            text(
                "SELECT canonical_id FROM cross_system_mappings "
                " WHERE source_system = :ss AND source_type = :st "
                "   AND source_id = :sid"
            ),
            {"ss": ss, "st": st, "sid": sid},
        ).fetchone()
        return row.canonical_id if row else None

    try:
        canonical_payload = apply_mapping(
            document, resource_key, source_payload,
            lookup_fn=_lookup, override=overrides,
        )
    except CrossSystemLookupMiss as miss:
        return HandlerError(
            status_code=409,
            body={
                "error_kind": "cross_system_lookup_miss",
                "missing": {
                    "source_system": miss.source_system,
                    "source_type": miss.source_type,
                    "source_id": miss.source_id,
                },
                "message": "Required cross-system lookup did not resolve. "
                           "Ensure the referenced entity has been ingested.",
            },
        )
    except ValueError as exc:
        return HandlerError(
            status_code=422,
            body={"error_kind": "mapping_apply_error",
                  "message": str(exc)},
        )

    write_field_set = (
        document.field_set(resource_key) | set(overrides.keys())
        if overrides
        else document.field_set(resource_key)
    )

    if (
        cfg.canonical_table in ("sales_orders", "purchase_orders")
        and not canonical_payload.get("warehouse_id")
        and token.get("warehouse_ids")
    ):
        canonical_payload["warehouse_id"] = int(token["warehouse_ids"][0])
        write_field_set = write_field_set | {"warehouse_id"}

    if (
        cfg.canonical_table == "sales_orders"
        and canonical_payload.get("status") == "CANCELLED"
    ):
        existing_so = db.execute(
            text(
                "SELECT so.so_id, so.status "
                "  FROM sales_orders so "
                "  JOIN cross_system_mappings csm ON csm.canonical_id = so.external_id "
                " WHERE csm.source_system = :ss "
                "   AND csm.source_type   = :st "
                "   AND csm.source_id     = :sid"
            ),
            {"ss": source_system, "st": cfg.canonical_type, "sid": external_id},
        ).fetchone()
        if existing_so is not None and existing_so.status != "CANCELLED":
            from services.sales_order_service import cancel_sales_order
            cancel_sales_order(
                db,
                so_id=existing_so.so_id,
                source="inbound",
                username=f"inbound:{source_system}",
            )

    is_new, canonical_id = _upsert_canonical(
        db, cfg, source_system, external_id, canonical_payload,
        write_field_set,
    )

    try:
        _write_inbound_lines(
            db, document, resource_key, canonical_id, canonical_payload,
        )
    except CrossSystemLookupMiss as miss:
        return HandlerError(
            status_code=409,
            body={
                "error_kind": "cross_system_lookup_miss",
                "missing": {
                    "source_system": miss.source_system,
                    "source_type": miss.source_type,
                    "source_id": miss.source_id,
                },
                "message": (
                    "Required cross-system lookup did not resolve on a "
                    "line item. Ensure the referenced entity has been "
                    "ingested."
                ),
            },
        )
    except _LinesInFlight as exc:
        return HandlerError(
            status_code=409,
            body={
                "error_kind": "lines_in_flight",
                "message": str(exc),
            },
        )
    except ValueError as exc:
        return HandlerError(
            status_code=422,
            body={"error_kind": "mapping_apply_error",
                  "message": str(exc)},
        )

    db.execute(
        text(
            f"UPDATE {cfg.inbound_table} "
            f"   SET status = 'superseded', superseded_at = NOW() "
            f" WHERE source_system = :ss AND external_id = :eid "
            f"   AND status = 'applied'"
        ),
        {"ss": source_system, "eid": external_id},
    )
    inbound_row = db.execute(
        text(
            f"INSERT INTO {cfg.inbound_table} "
            f"  (source_system, external_id, external_version, canonical_id, "
            f"   canonical_payload, source_payload, ingested_via_token_id) "
            f"VALUES (:ss, :eid, :ev, :cid, :cp, :sp, :tid) "
            f"RETURNING inbound_id, received_at"
        ),
        {
            "ss": source_system, "eid": external_id, "ev": external_version,
            "cid": str(canonical_id),
            "cp": json.dumps(canonical_payload, default=_json_default),
            "sp": json.dumps(source_payload, default=_json_default),
            "tid": token_id,
        },
    ).fetchone()

    db.execute(
        text(
            f"UPDATE {cfg.canonical_table} SET latest_inbound_id = :iid "
            f" WHERE external_id = :cid"
        ),
        {"iid": inbound_row.inbound_id, "cid": str(canonical_id)},
    )


    base_fields = document.field_set(resource_key)
    override_fields = set(overrides.keys()) if overrides else set()
    field_set = sorted(base_fields | override_fields)
    _write_audit_log(
        db,
        action_type="CREATE" if is_new else "UPDATE",
        entity_type=cfg.audit_entity_type,
        entity_id=inbound_row.inbound_id,
        token_id=token_id,
        details={
            "source_system": source_system,
            "external_id": external_id,
            "field_set": field_set,
            "override_fields": sorted(override_fields),
            "source_txn_id": str(source_txn_id) if source_txn_id else None,
        },
    )

    return HandlerOK(
        status_code=201,
        body={
            "inbound_id": inbound_row.inbound_id,
            "canonical_id": str(canonical_id),
            "canonical_type": cfg.canonical_type,
            "received_at": _iso(inbound_row.received_at),
            "warning": _DRAFT_WARNING,
        },
    )


_DRAFT_WARNING = (
    "Canonical model is DRAFT in v1.7.0. Schema may change at v2.0 "
    "(NetSuite validation)."
)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _json_default(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"non-serialisable value {type(value).__name__}: {value!r}")


def _upsert_canonical(
    db,
    cfg: _ResourceConfig,
    source_system: str,
    external_id: str,
    canonical_payload: Dict[str, Any],
    field_set: set,
) -> Tuple[bool, UUID]:

    existing_mapping = db.execute(
        text(
            "SELECT canonical_id FROM cross_system_mappings "
            " WHERE source_system = :ss AND source_type = :st "
            "   AND source_id = :sid"
        ),
        {"ss": source_system, "st": cfg.canonical_type, "sid": external_id},
    ).fetchone()

    write_payload = {
        k: v for k, v in canonical_payload.items()
        if k in field_set and not isinstance(v, list)
    }

    if existing_mapping is None:
        canonical_id = uuid.uuid4()

        if (
            cfg.canonical_table == "sales_orders"
            and _fraud_heuristic_enabled(db)
            and _addresses_diverge(write_payload)
        ):
            write_payload["status"] = "FRAUD_REVIEW"

        cols = list(write_payload.keys()) + ["external_id"]
        vals = list(write_payload.values()) + [canonical_id]
        if cfg.has_canonical_id_col:
            cols.append("canonical_id")
            vals.append(canonical_id)
        placeholders = ", ".join([f":{c}" for c in cols])
        col_list = ", ".join(cols)
        params = {c: v for c, v in zip(cols, vals)}
        try:
            db.execute(
                text(f"INSERT INTO {cfg.canonical_table} ({col_list}) "
                     f"VALUES ({placeholders})"),
                params,
            )
        except IntegrityError as exc:
            raise
        db.execute(
            text(
                "INSERT INTO cross_system_mappings "
                "  (source_system, source_type, source_id, "
                "   canonical_type, canonical_id) "
                "VALUES (:ss, :st, :sid, :ct, :cid)"
            ),
            {
                "ss": source_system, "st": cfg.canonical_type,
                "sid": external_id, "ct": cfg.canonical_type,
                "cid": str(canonical_id),
            },
        )
        return True, canonical_id

    canonical_id = existing_mapping.canonical_id
    if write_payload:
        set_clause = ", ".join([f"{c} = :{c}" for c in write_payload.keys()])
        if cfg.has_updated_at_col:
            set_clause += ", updated_at = NOW()"
        params = dict(write_payload)
        params["cid"] = str(canonical_id)
        db.execute(
            text(f"UPDATE {cfg.canonical_table} "
                 f"   SET {set_clause} "
                 f" WHERE external_id = :cid"),
            params,
        )
    db.execute(
        text(
            "UPDATE cross_system_mappings "
            "   SET last_updated_at = NOW() "
            " WHERE source_system = :ss AND source_type = :st "
            "   AND source_id = :sid"
        ),
        {"ss": source_system, "st": cfg.canonical_type, "sid": external_id},
    )
    return False, canonical_id


def _write_audit_log(
    db,
    *,
    action_type: str,
    entity_type: str,
    entity_id: int,
    token_id: int,
    details: Dict[str, Any],
) -> None:
    db.execute(
        text(
            "INSERT INTO audit_log "
            "  (action_type, entity_type, entity_id, user_id, details) "
            "VALUES (:at, :et, :eid, :uid, :d)"
        ),
        {
            "at": action_type,
            "et": entity_type,
            "eid": entity_id,
            "uid": f"system:wms_token:{token_id}",
            "d": json.dumps(details, default=_json_default),
        },
    )


class _LinesInFlight(Exception):
    pass


_LINE_RESOURCE_SPECS = {
    "purchase_orders": {
        "header_pk_col": "po_id",
        "line_table": "purchase_order_lines",
        "downstream_predicate": "quantity_received > 0",
        "downstream_label": "quantity_received",
    },
    "sales_orders": {
        "header_pk_col": "so_id",
        "line_table": "sales_order_lines",
        "downstream_predicate": (
            "quantity_allocated > 0 OR quantity_picked > 0 "
            "OR quantity_packed > 0 OR quantity_shipped > 0"
        ),
        "downstream_label": "quantity_allocated/picked/packed/shipped",
    },
}


def _write_inbound_lines(db, document, resource_key, canonical_id,
                          canonical_payload) -> None:
    spec = _LINE_RESOURCE_SPECS.get(resource_key)
    if spec is None:
        return

    rm = document.resources.get(resource_key)
    if rm is None or rm.line_items is None:
        return

    lines = canonical_payload.get(rm.line_items.canonical_path) or []
    if not lines:
        return

    header_pk_col = spec["header_pk_col"]
    canonical_table = resource_key
    header_row = db.execute(
        text(
            f"SELECT {header_pk_col} FROM {canonical_table} "
            f" WHERE external_id = :cid"
        ),
        {"cid": str(canonical_id)},
    ).fetchone()
    if header_row is None:
        raise RuntimeError(
            f"line write-through: {canonical_table} row missing for "
            f"canonical_id={canonical_id}"
        )
    header_pk = getattr(header_row, header_pk_col)

    line_table = spec["line_table"]
    in_flight = db.execute(
        text(
            f"SELECT COUNT(*) FROM {line_table} "
            f" WHERE {header_pk_col} = :hpk "
            f"   AND ({spec['downstream_predicate']})"
        ),
        {"hpk": header_pk},
    ).scalar()
    if in_flight > 0:
        raise _LinesInFlight(
            f"{resource_key}: {in_flight} existing line(s) on "
            f"{header_pk_col}={header_pk} have downstream activity "
            f"({spec['downstream_label']}). Cancel or complete the "
            f"in-flight work before re-POST."
        )

    parsed: List[Dict[str, Any]] = []
    for idx, line in enumerate(lines):
        item_uuid = line.get("item_id")
        if item_uuid is None:
            raise ValueError(
                f"{resource_key} line {idx}: item_id is required "
                "(declare cross_system_lookup on the line_items field)"
            )
        line_number = line.get("line_number")
        if line_number is None:
            line_number = idx + 1
        parsed.append({
            "idx": idx,
            "item_uuid": item_uuid,
            "raw_qty": line.get("quantity_ordered"),
            "ln": int(line_number),
        })

    id_by_uuid: Dict[str, int] = {}
    wanted = {str(p["item_uuid"]) for p in parsed}
    if wanted:
        for row in db.execute(
            text(
                "SELECT external_id, item_id FROM items "
                " WHERE external_id = ANY(CAST(:uuids AS uuid[]))"
            ),
            {"uuids": list(wanted)},
        ).fetchall():
            id_by_uuid[str(row.external_id)] = row.item_id

    resolved: List[Dict[str, Any]] = []
    for p in parsed:
        item_int_id = id_by_uuid.get(str(p["item_uuid"]))
        if item_int_id is None:
            raise CrossSystemLookupMiss(
                source_system=document.source_system,
                source_type="item",
                source_id=str(p["item_uuid"]),
            )
        qty = p["raw_qty"]
        if qty is None:
            raise ValueError(
                f"{resource_key} line {p['idx']}: quantity_ordered is required"
            )
        try:
            qty_int = int(qty)
        except (TypeError, ValueError):
            raise ValueError(
                f"{resource_key} line {p['idx']}: quantity_ordered "
                f"{qty!r} is not an integer"
            )
        if qty_int <= 0:
            raise ValueError(
                f"{resource_key} line {p['idx']}: quantity_ordered must be > 0"
            )
        resolved.append({
            "item_id": item_int_id,
            "qty": qty_int,
            "ln": p["ln"],
        })

    db.execute(
        text(f"DELETE FROM {line_table} WHERE {header_pk_col} = :hpk"),
        {"hpk": header_pk},
    )
    if resolved:
        values_sql = ", ".join(
            f"(:hpk, :item_id_{i}, :qty_{i}, :ln_{i})"
            for i in range(len(resolved))
        )
        params: Dict[str, Any] = {"hpk": header_pk}
        for i, r in enumerate(resolved):
            params[f"item_id_{i}"] = r["item_id"]
            params[f"qty_{i}"] = r["qty"]
            params[f"ln_{i}"] = r["ln"]
        db.execute(
            text(
                f"INSERT INTO {line_table} "
                f"({header_pk_col}, item_id, quantity_ordered, line_number) "
                f"VALUES {values_sql}"
            ),
            params,
        )
