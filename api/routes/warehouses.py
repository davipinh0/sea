from flask import Blueprint, g, jsonify
from sqlalchemy import text

from middleware.auth_middleware import require_auth, sees_areas, warehouse_scope_clause
from middleware.db import with_db

warehouses_bp = Blueprint("warehouses", __name__)


@warehouses_bp.route("/list")
@require_auth
@with_db
def list_warehouses():
    scope_clause, scope_params = warehouse_scope_clause("warehouse_id")
    rows = g.db.execute(
        text(
            f"""
            SELECT w.warehouse_id, w.warehouse_name, w.warehouse_code, w.destino,
                   a.nome AS destino_label
            FROM warehouses w LEFT JOIN sea_area_tipos a ON a.codigo = w.destino
            WHERE w.is_active = TRUE {scope_clause} AND (w.destino = 'ORDEM' OR :areas)
            ORDER BY w.warehouse_name
            """
        ),
        {**scope_params, "areas": sees_areas()},
    ).fetchall()
    warehouses = [
        {"id": r.warehouse_id, "name": r.warehouse_name, "code": r.warehouse_code,
         "destino": r.destino, "destino_label": r.destino_label}
        for r in rows
    ]
    return jsonify({"warehouses": warehouses})
