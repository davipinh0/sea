from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set
from uuid import UUID

import yaml
from jsonpath_ng import parse as _jsonpath_parse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from simpleeval import EvalWithCompoundTypes


_LOG = logging.getLogger("services.mapping_loader")


_DERIVED_FUNCTIONS = {
    "int": int,
    "float": float,
    "str": str,
    "len": len,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
}


def _validate_expression_shape(expression: str) -> None:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"unparseable expression: {exc.msg}") from exc

    allowed_names = {"source"} | set(_DERIVED_FUNCTIONS.keys())
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in allowed_names:
                raise ValueError(
                    f"forbidden name {node.id!r} "
                    f"(allowed: 'source' and {sorted(_DERIVED_FUNCTIONS.keys())})"
                )
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise ValueError(
                    f"forbidden attribute {node.attr!r} "
                    "(underscore-prefixed attributes are disallowed)"
                )
        elif isinstance(node, ast.Call):
            func = node.func
            if not (isinstance(func, ast.Name) and func.id in _DERIVED_FUNCTIONS):
                func_repr = (
                    ast.unparse(func) if hasattr(ast, "unparse")
                    else type(func).__name__
                )
                raise ValueError(
                    f"forbidden call target {func_repr!r} "
                    f"(allowed callables: {sorted(_DERIVED_FUNCTIONS.keys())})"
                )


CANONICAL_RESOURCE_TYPES = {
    "sales_orders": "sales_order",
    "items": "item",
    "customers": "customer",
    "vendors": "vendor",
    "purchase_orders": "purchase_order",
}


class _StrictModel(BaseModel):

    model_config = ConfigDict(extra="forbid", strict=True)


class CrossSystemLookup(_StrictModel):
    source_type: str
    source_system: Optional[str] = None


class DerivedExpression(_StrictModel):
    expression: str
    when_present: Optional[str] = None


class FieldMapping(_StrictModel):
    canonical: str
    type: str
    source_path: Optional[str] = None
    required: bool = False
    cross_system_lookup: Optional[CrossSystemLookup] = None
    derived: Optional[DerivedExpression] = None
    default: Any = None
    rename: Optional[str] = None
    enum_values: Optional[List[str]] = None
    max_digits: Optional[int] = None
    decimal_places: Optional[int] = None
    ge: Optional[Decimal] = None
    le: Optional[Decimal] = None

    @field_validator("ge", "le", mode="before")
    @classmethod
    def _coerce_bound_to_decimal(cls, v):
        if v is None or isinstance(v, Decimal):
            return v
        if isinstance(v, (int, float, str)):
            return Decimal(str(v))
        raise ValueError(f"cannot coerce {v!r} to Decimal bound")

    @model_validator(mode="after")
    def _check_field_shape(self) -> "FieldMapping":
        if self.type not in {
            "string", "integer", "decimal", "boolean", "uuid",
            "iso_timestamp", "enum",
        }:
            raise ValueError(f"unknown field type: {self.type!r}")
        if self.type == "enum" and not self.enum_values:
            raise ValueError("type='enum' requires enum_values")
        if self.derived is None and self.source_path is None and self.default is None:
            raise ValueError(
                f"field {self.canonical!r}: one of source_path / derived / default required"
            )
        for attr in ("max_digits", "decimal_places", "ge", "le"):
            if getattr(self, attr) is not None and self.type != "decimal":
                raise ValueError(
                    f"field {self.canonical!r}: {attr} only valid for type='decimal'"
                )
        if self.max_digits is not None and self.max_digits <= 0:
            raise ValueError(
                f"field {self.canonical!r}: max_digits must be positive"
            )
        if self.decimal_places is not None and self.decimal_places < 0:
            raise ValueError(
                f"field {self.canonical!r}: decimal_places must be non-negative"
            )
        if (self.max_digits is not None and self.decimal_places is not None
                and self.decimal_places > self.max_digits):
            raise ValueError(
                f"field {self.canonical!r}: decimal_places > max_digits"
            )
        return self


class LineItemMapping(_StrictModel):
    source_path: str
    canonical_path: str
    fields: List[FieldMapping]


class ResourceMapping(_StrictModel):
    canonical_type: str
    fields: List[FieldMapping]
    line_items: Optional[LineItemMapping] = None

    @model_validator(mode="after")
    def _check_canonical_type(self) -> "ResourceMapping":
        if self.canonical_type not in set(CANONICAL_RESOURCE_TYPES.values()):
            raise ValueError(
                f"canonical_type {self.canonical_type!r} not in "
                f"{sorted(set(CANONICAL_RESOURCE_TYPES.values()))}"
            )
        return self


class MappingDocument(_StrictModel):
    mapping_version: str
    source_system: str
    version_compare: str
    resources: Dict[str, ResourceMapping]

    @model_validator(mode="after")
    def _check_resource_keys(self) -> "MappingDocument":
        for key in self.resources:
            if key not in CANONICAL_RESOURCE_TYPES:
                raise ValueError(
                    f"unknown resource key {key!r}; expected one of "
                    f"{sorted(CANONICAL_RESOURCE_TYPES)}"
                )
        if self.version_compare not in {"iso_timestamp", "integer", "lexicographic"}:
            raise ValueError(
                f"version_compare {self.version_compare!r} must be "
                "'iso_timestamp', 'integer', or 'lexicographic'"
            )
        return self

    def field_set(self, resource_key: str) -> Set[str]:
        rm = self.resources.get(resource_key)
        if rm is None:
            return set()
        return {f.canonical for f in rm.fields}


class CrossSystemLookupMiss(Exception):

    def __init__(self, source_system: str, source_type: str, source_id: str):
        self.source_system = source_system
        self.source_type = source_type
        self.source_id = source_id
        super().__init__(
            f"cross_system_lookup miss: ({source_system}, {source_type}, {source_id})"
        )


@dataclass(frozen=True)
class LoadedMappingFile:

    document: MappingDocument
    path: str
    sha256: str


class MappingRegistry:

    def __init__(self) -> None:
        self._by_source: Dict[str, LoadedMappingFile] = {}

    def for_source(self, source_system: str) -> Optional[MappingDocument]:
        loaded = self._by_source.get(source_system)
        return loaded.document if loaded else None

    def loaded_files(self) -> List[LoadedMappingFile]:
        return list(self._by_source.values())

    def register(self, loaded: LoadedMappingFile) -> None:
        if loaded.document.source_system in self._by_source:
            raise ValueError(
                f"duplicate mapping for source_system "
                f"{loaded.document.source_system!r}"
            )
        self._by_source[loaded.document.source_system] = loaded

    def clear(self) -> None:
        self._by_source.clear()


def _read_yaml(path: Path) -> tuple[Dict[str, Any], str]:
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    parsed = yaml.safe_load(raw)
    if not isinstance(parsed, dict):
        raise ValueError(f"{path}: top-level must be a mapping")
    return parsed, sha


def load_directory(
    mappings_dir: str | os.PathLike[str],
    *,
    registry: Optional[MappingRegistry] = None,
) -> MappingRegistry:
    registry = registry or MappingRegistry()
    base = Path(mappings_dir)
    if not base.is_dir():
        raise FileNotFoundError(f"mappings dir not found: {base}")
    for entry in sorted(base.iterdir()):
        if entry.suffix.lower() not in (".yaml", ".yml", ".json"):
            continue
        parsed, sha = _read_yaml(entry)
        document = MappingDocument.model_validate(parsed)
        expected = entry.stem
        if document.source_system != expected:
            raise ValueError(
                f"{entry}: source_system {document.source_system!r} "
                f"does not match filename stem {expected!r}"
            )
        registry.register(
            LoadedMappingFile(document=document, path=str(entry), sha256=sha)
        )
    return registry


def _resolve_jsonpath(expr: str, payload: Any) -> Optional[Any]:
    parsed = _jsonpath_parse(expr)
    matches = parsed.find(payload)
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0].value
    return [m.value for m in matches]


def _eval_derived(
    expr: DerivedExpression,
    *,
    source_payload: Any,
    field_source_path: Optional[str],
) -> Any:
    if expr.when_present is not None:
        if _resolve_jsonpath(expr.when_present, source_payload) is None:
            return _SENTINEL_FALLBACK
    _validate_expression_shape(expr.expression)
    namespace = {"source": _AttrDict.wrap(source_payload)}
    evaluator = EvalWithCompoundTypes(
        functions=dict(_DERIVED_FUNCTIONS),
        names=namespace,
    )
    return evaluator.eval(expr.expression)


_SENTINEL_FALLBACK = object()


class _AttrDict(dict):

    @classmethod
    def wrap(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return cls({k: cls.wrap(v) for k, v in value.items()})
        if isinstance(value, list):
            return [cls.wrap(v) for v in value]
        return value

    def __getattr__(self, key: str) -> Any:
        if key.startswith("_"):
            raise AttributeError(key)
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc


LookupFn = Callable[[str, str, str], Optional[UUID]]
"""(source_system, source_type, source_id) -> canonical_id or None."""


def apply(
    document: MappingDocument,
    resource_key: str,
    source_payload: Any,
    *,
    lookup_fn: Optional[LookupFn] = None,
    override: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    rm = document.resources.get(resource_key)
    if rm is None:
        raise KeyError(f"mapping for resource_key {resource_key!r} not declared")
    out: Dict[str, Any] = {}
    for field in rm.fields:
        out[field.canonical] = _resolve_field(
            field, source_payload, document, lookup_fn,
        )
    if rm.line_items is not None:
        line_blocks = _resolve_jsonpath(rm.line_items.source_path, source_payload) or []
        if not isinstance(line_blocks, list):
            line_blocks = [line_blocks]
        out_lines: List[Dict[str, Any]] = []
        for block in line_blocks:
            line_out: Dict[str, Any] = {}
            for field in rm.line_items.fields:
                line_out[field.canonical] = _resolve_field(
                    field, block, document, lookup_fn,
                )
            out_lines.append(line_out)
        out[rm.line_items.canonical_path] = out_lines
    if override:
        out.update(override)
    return out


def _resolve_field(
    field: FieldMapping,
    payload: Any,
    document: MappingDocument,
    lookup_fn: Optional[LookupFn],
) -> Any:
    if field.derived is not None:
        try:
            v = _eval_derived(
                field.derived,
                source_payload=payload,
                field_source_path=field.source_path,
            )
        except CrossSystemLookupMiss:
            raise
        except Exception as exc:
            raise ValueError(
                f"derived expression for {field.canonical!r} failed: {exc}"
            ) from exc
        if v is _SENTINEL_FALLBACK:
            v = (
                _resolve_jsonpath(field.source_path, payload)
                if field.source_path is not None
                else field.default
            )
        return _coerce_or_default(field, v)

    if field.cross_system_lookup is not None:
        if field.source_path is None:
            raise ValueError(
                f"field {field.canonical!r}: cross_system_lookup requires source_path"
            )
        source_id = _resolve_jsonpath(field.source_path, payload)
        if source_id is None:
            return _coerce_or_default(field, None)
        cs = field.cross_system_lookup
        ss = cs.source_system or document.source_system
        if lookup_fn is None:
            raise RuntimeError(
                "apply() called without lookup_fn but mapping declares "
                "cross_system_lookup"
            )
        canonical_id = lookup_fn(ss, cs.source_type, str(source_id))
        if canonical_id is None:
            if field.required:
                raise CrossSystemLookupMiss(ss, cs.source_type, str(source_id))
            return _coerce_or_default(field, None)
        return canonical_id

    v = (
        _resolve_jsonpath(field.source_path, payload)
        if field.source_path is not None
        else None
    )
    if v is None and field.default is not None:
        v = field.default
    if v is None and field.required:
        raise ValueError(f"field {field.canonical!r}: required path missing")
    return _coerce_or_default(field, v)


def _coerce_or_default(field: FieldMapping, value: Any) -> Any:
    if value is None:
        return None
    if field.type == "enum":
        if value not in (field.enum_values or []):
            raise ValueError(
                f"field {field.canonical!r}: value {value!r} not in enum_values"
            )
        return value
    if field.type == "decimal":
        return _coerce_decimal(field, value)
    return value


def _coerce_decimal(field: FieldMapping, value: Any) -> Decimal:
    try:
        if isinstance(value, Decimal):
            d = value
        elif isinstance(value, bool):
            raise ValueError("boolean cannot be coerced to decimal")
        elif isinstance(value, (int, float, str)):
            d = Decimal(str(value))
        else:
            raise ValueError(f"unsupported type {type(value).__name__}")
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(
            f"field {field.canonical!r}: cannot coerce {value!r} to decimal: {exc}"
        )

    if field.decimal_places is not None:
        exp = d.as_tuple().exponent
        if not isinstance(exp, int):
            raise ValueError(
                f"field {field.canonical!r}: non-finite decimal {value!r}"
            )
        if exp < -field.decimal_places:
            raise ValueError(
                f"field {field.canonical!r}: value {value!r} has more than "
                f"{field.decimal_places} decimal place(s)"
            )

    if field.max_digits is not None:
        digits = len(d.as_tuple().digits)
        if digits > field.max_digits:
            raise ValueError(
                f"field {field.canonical!r}: value {value!r} has more than "
                f"{field.max_digits} significant digit(s)"
            )

    if field.ge is not None and d < field.ge:
        raise ValueError(
            f"field {field.canonical!r}: value {value!r} is less than ge={field.ge}"
        )
    if field.le is not None and d > field.le:
        raise ValueError(
            f"field {field.canonical!r}: value {value!r} exceeds le={field.le}"
        )

    return d


def _git_sha_if_available() -> Optional[str]:
    for path in ("/app/BUILD_VERSION", "BUILD_VERSION"):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                v = fh.read().strip()
                return v or None
        except (OSError, FileNotFoundError):
            continue
    return None


def _allowlisted_source_systems(conn) -> Set[str]:
    cur = conn.cursor()
    cur.execute("SELECT source_system FROM inbound_source_systems_allowlist")
    rows = {r[0] for r in cur.fetchall()}
    cur.close()
    return rows


_CANONICAL_TYPE_TO_TABLE = {
    "sales_order": "sales_orders",
    "item": "items",
    "customer": "customers",
    "vendor": "vendors",
    "purchase_order": "purchase_orders",
}


def _canonical_columns(conn, table: str) -> Set[str]:
    cur = conn.cursor()
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        " WHERE table_name = %s",
        (table,),
    )
    cols = {r[0] for r in cur.fetchall()}
    cur.close()
    return cols


def _validate_canonical_columns(conn, registry: MappingRegistry) -> None:
    problems: list[str] = []
    for loaded in registry.loaded_files():
        for resource_key, resource in loaded.document.resources.items():
            table = _CANONICAL_TYPE_TO_TABLE.get(resource.canonical_type)
            if table is None:
                problems.append(
                    f"{loaded.path}: resource {resource_key!r} declares "
                    f"unknown canonical_type {resource.canonical_type!r}"
                )
                continue
            columns = _canonical_columns(conn, table)
            if not columns:
                problems.append(
                    f"{loaded.path}: canonical table {table!r} has no "
                    f"columns visible in information_schema (table missing?)"
                )
                continue
            for field in resource.fields:
                if field.canonical not in columns:
                    problems.append(
                        f"{loaded.path}: resource {resource_key!r} field "
                        f"canonical={field.canonical!r} is not a column on "
                        f"{table}; columns: {sorted(columns)}"
                    )
    if problems:
        raise RuntimeError(
            "mapping doc canonical-column validation failed:\n  - "
            + "\n  - ".join(problems)
            + "\nFix the mapping doc(s) or the canonical schema and "
            "restart. (See db/migrations/ for the table definition.)"
        )


def _validate_derived_expressions(registry: MappingRegistry) -> None:
    problems: list[str] = []
    for loaded in registry.loaded_files():
        for resource_key, resource in loaded.document.resources.items():
            for field in resource.fields:
                if field.derived is None:
                    continue
                try:
                    _validate_expression_shape(field.derived.expression)
                except ValueError as exc:
                    problems.append(
                        f"{loaded.path}: resource {resource_key!r} field "
                        f"canonical={field.canonical!r} expression="
                        f"{field.derived.expression!r}: {exc}"
                    )
            if resource.line_items is not None:
                for field in resource.line_items.fields:
                    if field.derived is None:
                        continue
                    try:
                        _validate_expression_shape(field.derived.expression)
                    except ValueError as exc:
                        problems.append(
                            f"{loaded.path}: resource {resource_key!r} "
                            f"line_items field canonical={field.canonical!r} "
                            f"expression={field.derived.expression!r}: {exc}"
                        )
    if problems:
        raise RuntimeError(
            "mapping doc derived-expression validation failed:\n  - "
            + "\n  - ".join(problems)
            + "\nFix the mapping doc(s) and restart. Derived expressions "
            "may reference 'source.<path>' and the whitelisted callables "
            f"{sorted(_DERIVED_FUNCTIONS.keys())}; attribute names "
            "starting with '_' and arbitrary call targets are rejected."
        )


def _write_load_audit(conn, loaded: LoadedMappingFile) -> None:
    details = {
        "source_system": loaded.document.source_system,
        "path": loaded.path,
        "sha256": loaded.sha256,
        "mapping_version": loaded.document.mapping_version,
        "version_compare": loaded.document.version_compare,
        "resource_count": len(loaded.document.resources),
        "git_sha_if_available": _git_sha_if_available(),
    }
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO audit_log
            (action_type, entity_type, entity_id, user_id, details)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (
            "MAPPING_DOCUMENT_LOAD",
            "INBOUND_MAPPING",
            0,
            "system:mapping_loader",
            json.dumps(details),
        ),
    )
    cur.close()


def boot_load(
    database_url: str,
    mappings_dir: str | os.PathLike[str],
    *,
    require_allowlisted: bool = True,
) -> MappingRegistry:
    import psycopg2

    registry = load_directory(mappings_dir)
    loaded_sources = {f.document.source_system for f in registry.loaded_files()}

    conn = psycopg2.connect(database_url)
    try:
        conn.autocommit = False
        if require_allowlisted:
            allowlisted = _allowlisted_source_systems(conn)
            missing = allowlisted - loaded_sources
            extra = loaded_sources - allowlisted
            if missing:
                raise RuntimeError(
                    f"mapping doc missing for allowlisted source_system(s): "
                    f"{sorted(missing)}. Place the YAML at "
                    f"{Path(mappings_dir)}/<source_system>.yaml or remove the "
                    f"row from inbound_source_systems_allowlist."
                )
            if extra:
                raise RuntimeError(
                    f"mapping doc loaded for non-allowlisted source_system(s): "
                    f"{sorted(extra)}. Add the row to "
                    f"inbound_source_systems_allowlist or remove the YAML."
                )
        _validate_canonical_columns(conn, registry)
        _validate_derived_expressions(registry)
        for loaded in registry.loaded_files():
            _write_load_audit(conn, loaded)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    _LOG.info(
        "mapping_loader: %d document(s) loaded from %s",
        len(loaded_sources), mappings_dir,
    )
    return registry
