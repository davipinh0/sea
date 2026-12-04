import json
import os
from typing import Dict, Tuple

from jsonschema import Draft202012Validator

V150_CATALOG: Tuple[Tuple[str, int, str], ...] = (
    ("receipt.completed",    1, "item_receipt"),
    ("receipt.cancelled",    1, "item_receipt"),
    ("inventorytransfer.completed", 1, "inventory_transfer"),
    ("inventoryadjusted.completed", 1, "inventory_adjustment"),
    ("pick.confirmed",       1, "sales_order"),
    ("pack.confirmed",       1, "sales_order"),
    ("ship.confirmed",       1, "sales_order"),
    ("cycle_count.adjusted", 1, "inventory_adjustment"),
    ("ship.voided",          1, "sales_order"),
    ("backorder.opened",      1, "sales_order"),
    ("backorder.fulfillable", 1, "sales_order"),
    ("backorder.cancelled",   1, "sales_order"),
    ("salesorderedit.completed", 1, "sales_order"),
    ("purchaseorderedit.completed", 1, "purchase_order"),
    ("return.received", 1, "item_receipt"),
)

_SCHEMAS_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "schemas_v1", "events")
)

_validators: Dict[Tuple[str, int], Draft202012Validator] = {}


def _load_all() -> None:
    _validators.clear()
    for event_type, version, _aggregate_type in V150_CATALOG:
        path = os.path.join(_SCHEMAS_DIR, event_type, f"{version}.json")
        if not os.path.exists(path):
            raise RuntimeError(
                f"events_schema_registry: missing schema file for "
                f"({event_type!r}, {version}) at {path}"
            )
        with open(path, "r", encoding="utf-8") as f:
            try:
                schema = json.load(f)
            except json.JSONDecodeError as e:
                raise RuntimeError(
                    f"events_schema_registry: {path} is not valid JSON: {e}"
                ) from e
        try:
            Draft202012Validator.check_schema(schema)
        except Exception as e:
            raise RuntimeError(
                f"events_schema_registry: {path} is not a valid Draft 2020-12 schema: {e}"
            ) from e
        _validators[(event_type, version)] = Draft202012Validator(schema)


_load_all()


def get_validator(event_type: str, event_version: int) -> Draft202012Validator:
    try:
        return _validators[(event_type, event_version)]
    except KeyError as e:
        raise KeyError(
            f"events_schema_registry: no schema registered for "
            f"({event_type!r}, {event_version})"
        ) from e


def known_types(event_types_filter=None):
    if event_types_filter is None:
        allow = None
    else:
        allow = set(event_types_filter)
    grouped: Dict[str, dict] = {}
    for event_type, version, aggregate_type in V150_CATALOG:
        if allow is not None and event_type not in allow:
            continue
        entry = grouped.setdefault(
            event_type,
            {"event_type": event_type, "versions": [], "aggregate_type": aggregate_type},
        )
        entry["versions"].append(version)
    for entry in grouped.values():
        entry["versions"].sort()
    return list(grouped.values())


def schema_path(event_type: str, version: int) -> str:
    return os.path.join(_SCHEMAS_DIR, event_type, f"{version}.json")


def schemas_dir() -> str:
    return _SCHEMAS_DIR
