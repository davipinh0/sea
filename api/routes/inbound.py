import uuid
from datetime import timezone

from flask import Blueprint, current_app, g, jsonify, make_response, request
from psycopg2.errors import IntegrityError as _PsycopgIntegrityError
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError as _SAIntegrityError

from middleware.auth_middleware import require_wms_token
from middleware.db import with_db
from schemas.inbound import InboundBody
from services.audit_service import write_audit_log
from services.events_service import emit_event, resolve_source_external_id
from services.inbound_service import (
    HandlerError,
    HandlerOK,
    get_max_body_kb,
    handle_inbound,
)
from services.inventory_service import (
    add_inventory,
    set_inventory_quantity,
    release_satisfiable_backorders,
    RELEASE_SOURCE_SYNC,
)
from services.webhook_dispatcher.backorder_notifier import (
    dispatch_backorder_notification,
)
from services.mapping_loader import MappingDocument
from services.rate_limit import limiter
from constants import ACTION_ADJUST, ADJ_APPROVED


inbound_bp = Blueprint("inbound", __name__)


@inbound_bp.route("/mapping-schema", methods=["GET"])
def mapping_schema():
    response = make_response(jsonify(build_mapping_schema()))
    response.headers["Cache-Control"] = "public, max-age=300"
    response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
    return response


def build_mapping_schema() -> dict:
    schema = MappingDocument.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "SEA Inbound Mapping Document"
    return schema


def _serialise(result) -> "Response":
    if isinstance(result, HandlerOK):
        body = jsonify(result.body)
        response = make_response(body, result.status_code)
    elif isinstance(result, HandlerError):
        body = jsonify(result.body)
        response = make_response(body, result.status_code)
        if result.headers:
            for k, v in result.headers.items():
                response.headers[k] = v
    else:
        raise RuntimeError(f"unknown handler result: {result!r}")
    response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
    return response


def _resource_post(resource_key: str):

    def handler():
        cap_bytes = get_max_body_kb() * 1024
        if request.content_length is not None and request.content_length > cap_bytes:
            response = make_response(
                jsonify({
                    "error_kind": "body_too_large",
                    "max_body_kb": get_max_body_kb(),
                }),
                413,
            )
            response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
            return response

        try:
            body = InboundBody.model_validate(request.get_json(silent=False))
        except ValidationError as exc:
            response = make_response(
                jsonify({
                    "error_kind": "validation_error",
                    "details": exc.errors(include_url=False),
                }),
                422,
            )
            response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
            return response

        registry = current_app.config.get("MAPPING_REGISTRY")
        try:
            result = handle_inbound(
                db=g.db,
                resource_key=resource_key,
                body=body.model_dump(),
                token=g.current_token,
                registry=registry,
                source_txn_id=getattr(g, "source_txn_id", None),
            )
        except _SAIntegrityError as exc:
            g.db.rollback()
            response = make_response(
                jsonify({
                    "error_kind": "canonical_constraint_violation",
                    "message": _trim(str(exc.orig if exc.orig else exc)),
                }),
                422,
            )
            response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
            return response
        except _PsycopgIntegrityError as exc:
            g.db.rollback()
            response = make_response(
                jsonify({
                    "error_kind": "canonical_constraint_violation",
                    "message": _trim(str(exc)),
                }),
                422,
            )
            response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
            return response
        except Exception:
            g.db.rollback()
            raise

        if isinstance(result, HandlerOK):
            g.db.commit()
        else:
            g.db.rollback()
        return _serialise(result)

    return handler


def _trim(msg: str, n: int = 400) -> str:
    s = msg.replace("\n", " ").strip()
    return s if len(s) <= n else s[:n] + "..."


def register_inbound_resource(resource_key: str, endpoint_suffix: str) -> None:
    import os
    rate_limit = os.getenv("INBOUND_RATE_LIMIT_PER_MINUTE", "500")
    handler = _resource_post(resource_key)
    handler = with_db(handler)
    handler = require_wms_token(handler)
    handler = limiter.limit(f"{rate_limit} per minute")(handler)
    inbound_bp.add_url_rule(
        f"/{resource_key}",
        endpoint=f"post_{endpoint_suffix}",
        view_func=handler,
        methods=["POST"],
    )


register_inbound_resource("sales_orders", "sales_orders")
register_inbound_resource("items", "items")
register_inbound_resource("customers", "customers")


def _inventory_update_post():
    cap_bytes = get_max_body_kb() * 1024
    if request.content_length is not None and request.content_length > cap_bytes:
        response = make_response(
            jsonify({"error_kind": "body_too_large", "max_body_kb": get_max_body_kb()}),
            413,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    try:
        body = InboundBody.model_validate(request.get_json(silent=False))
    except ValidationError as exc:
        response = make_response(
            jsonify({"error_kind": "validation_error", "details": exc.errors(include_url=False)}),
            422,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    sp = body.source_payload or {}
    required = ("item_external_id", "bin_code", "warehouse_id", "target_quantity", "reason_code")
    missing = [k for k in required if k not in sp]
    if missing:
        response = make_response(
            jsonify({"error_kind": "missing_source_payload_fields", "missing": missing}),
            422,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    try:
        item_external_id = str(sp["item_external_id"])
        bin_code = str(sp["bin_code"])
        warehouse_id = int(sp["warehouse_id"])
        target_quantity = int(sp["target_quantity"])
        reason_code = str(sp["reason_code"])
    except (TypeError, ValueError) as exc:
        response = make_response(
            jsonify({"error_kind": "invalid_payload_types", "message": str(exc)[:200]}),
            422,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    if target_quantity < 0:
        response = make_response(
            jsonify({"error_kind": "negative_target_quantity", "target_quantity": target_quantity}),
            422,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    source_system = g.current_token.get("source_system") if g.current_token else None
    if not source_system:
        response = make_response(jsonify({"error_kind": "token_missing_source_system"}), 401)
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    item_row = g.db.execute(
        text("""
            SELECT i.item_id, i.sku, i.external_id
            FROM cross_system_mappings csm
            JOIN items i ON i.external_id = csm.canonical_id
            WHERE csm.source_system = :ss
              AND csm.source_type = 'item'
              AND csm.source_id = :sid
        """),
        {"ss": source_system, "sid": item_external_id},
    ).fetchone()
    if not item_row:
        response = make_response(
            jsonify({
                "error_kind": "item_not_found",
                "item_external_id": item_external_id,
                "source_system": source_system,
            }),
            404,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response
    item_id = item_row.item_id

    bin_row = g.db.execute(
        text("SELECT bin_id, bin_code, external_id FROM bins WHERE warehouse_id = :wh AND bin_code = :bc"),
        {"wh": warehouse_id, "bc": bin_code},
    ).fetchone()
    if not bin_row:
        response = make_response(
            jsonify({
                "error_kind": "bin_not_found",
                "warehouse_id": warehouse_id,
                "bin_code": bin_code,
            }),
            404,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response
    bin_id = bin_row.bin_id

    inv_row = g.db.execute(
        text("""
            SELECT inventory_id, quantity_on_hand FROM inventory
            WHERE item_id = :iid AND bin_id = :bid FOR UPDATE
        """),
        {"iid": item_id, "bid": bin_id},
    ).fetchone()
    current_quantity = inv_row.quantity_on_hand if inv_row else 0
    quantity_change = target_quantity - current_quantity

    if quantity_change == 0:
        response = make_response(
            jsonify({
                "applied_delta": 0,
                "current_quantity": current_quantity,
                "target_quantity": target_quantity,
                "warehouse_id": warehouse_id,
                "bin_id": bin_id,
                "item_id": item_id,
                "noop": True,
            }),
            200,
        )
        response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
        return response

    _deferred_notifications = []
    try:
        if quantity_change > 0:
            adjustment_type = "ADD"
            add_inventory(g.db, item_id, bin_id, warehouse_id, quantity_change)
            release_satisfiable_backorders(
                g.db,
                warehouse_id=warehouse_id,
                item_id=item_id,
                source_txn_id=g.source_txn_id,
                deferred_notifications=_deferred_notifications,
                source=RELEASE_SOURCE_SYNC,
            )
        else:
            adjustment_type = "REMOVE"
            qty_remove = abs(quantity_change)
            new_qty = current_quantity - qty_remove
            set_inventory_quantity(g.db, inv_row.inventory_id, new_qty)
    except Exception:
        g.db.rollback()
        raise

    adjusted_by_user_id = (g.current_token.get("user_id") if g.current_token else None) or 1
    adj_row = g.db.execute(
        text("""
            INSERT INTO inventory_adjustments (
                item_id, bin_id, warehouse_id, quantity_change,
                reason_code, reason_detail, status,
                adjusted_by, adjusted_at, external_id
            )
            VALUES (
                :iid, :bid, :wid, :qty_change,
                :reason_code, :reason_detail, :status,
                :user_id, NOW(), :ext_id
            )
            RETURNING adjustment_id, adjusted_at, external_id
        """),
        {
            "iid": item_id, "bid": bin_id, "wid": warehouse_id,
            "qty_change": quantity_change,
            "reason_code": reason_code[:60],
            "reason_detail": f"Pipe B inbound adjustment from upstream external_id={body.external_id}",
            "status": ADJ_APPROVED,
            "user_id": adjusted_by_user_id,
            "ext_id": str(uuid.uuid4()),
        },
    ).fetchone()

    write_audit_log(
        g.db, ACTION_ADJUST, "ITEM", item_id,
        user_id=adjusted_by_user_id,
        warehouse_id=warehouse_id,
        details={
            "adjustment_id": adj_row.adjustment_id,
            "adjustment_type": adjustment_type,
            "bin_id": bin_id,
            "quantity": quantity_change,
            "reason_code": reason_code,
            "source_external_id": body.external_id,
            "source_system": source_system,
            "token_name": g.current_token.get("token_name") if g.current_token else None,
        },
    )

    item_source_external_id = (
        resolve_source_external_id(g.db, "item", item_row.external_id)
        or str(item_row.external_id)
    )
    emit_event(
        g.db,
        event_type="inventoryadjusted.completed",
        event_version=1,
        aggregate_type="inventory_adjustment",
        aggregate_id=adj_row.adjustment_id,
        aggregate_external_id=adj_row.external_id,
        warehouse_id=warehouse_id,
        source_txn_id=getattr(g, "source_txn_id", None),
        payload={
            "adjustment_external_id": str(adj_row.external_id),
            "item_external_id": item_source_external_id,
            "bin_external_id": str(bin_row.external_id),
            "quantity_delta": quantity_change,
            "reason_code": reason_code,
            "applied_by_user_external_id": None,
            "applied_at": adj_row.adjusted_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )

    g.db.commit()

    for event_type, payload, wid in _deferred_notifications:
        dispatch_backorder_notification(
            event_type=event_type, payload=payload, warehouse_id=wid,
        )

    response = make_response(
        jsonify({
            "canonical_id": str(adj_row.external_id),
            "adjustment_id": adj_row.adjustment_id,
            "applied_delta": quantity_change,
            "current_quantity": target_quantity,
            "target_quantity": target_quantity,
            "warehouse_id": warehouse_id,
            "bin_id": bin_id,
            "item_id": item_id,
            "noop": False,
        }),
        201,
    )
    response.headers["X-SEA-Canonical-Model"] = "DRAFT-v1"
    return response


def register_inventory_update_route() -> None:
    import os
    rate_limit = os.getenv("INBOUND_RATE_LIMIT_PER_MINUTE", "500")
    handler = _inventory_update_post
    handler = with_db(handler)
    handler = require_wms_token(handler)
    handler = limiter.limit(f"{rate_limit} per minute")(handler)
    inbound_bp.add_url_rule(
        "/inventory_update",
        endpoint="post_inventory_update",
        view_func=handler,
        methods=["POST"],
    )


register_inventory_update_route()
register_inbound_resource("vendors", "vendors")
register_inbound_resource("purchase_orders", "purchase_orders")
