from functools import wraps

from flask import jsonify, request
from pydantic import ValidationError


def _safe_errors(exc):
    result = []
    for err in exc.errors():
        result.append({
            "type": err["type"],
            "loc": list(err["loc"]),
            "msg": err["msg"],
        })
    return result


_ALWAYS_ALLOWED_KEYS = frozenset({"warehouse_id"})


def _allowed_field_names(schema_class) -> set:
    names = set(_ALWAYS_ALLOWED_KEYS)
    for name, field in schema_class.model_fields.items():
        names.add(name)
        if field.alias:
            names.add(field.alias)
        if field.validation_alias and isinstance(field.validation_alias, str):
            names.add(field.validation_alias)
    return names


def validate_body(schema_class):
    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if request.method in ("POST", "PUT", "PATCH"):
                if request.mimetype != "application/json":
                    return jsonify({
                        "error": "unsupported_media_type",
                        "message": "Content-Type deve ser application/json",
                    }), 415
            raw = request.get_json(silent=True) or {}
            if isinstance(raw, dict):
                allowed = _allowed_field_names(schema_class)
                extras = [k for k in raw.keys() if k not in allowed]
                if extras:
                    return jsonify({
                        "error": "validation_error",
                        "details": [
                            {
                                "type": "extra_forbidden",
                                "loc": [k],
                                "msg": f"Campo desconhecido: {k}",
                            }
                            for k in extras
                        ],
                    }), 400
            try:
                data = schema_class(**raw)
            except ValidationError as e:
                return jsonify({
                    "error": "validation_error",
                    "details": _safe_errors(e),
                }), 400
            return f(*args, validated=data, **kwargs)
        return wrapped
    return decorator
