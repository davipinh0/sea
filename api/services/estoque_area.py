from __future__ import annotations

from sqlalchemy import bindparam, text

from constants import BIN_PICKABLE_STAGING, BIN_STAGING
from services import destino

_STAGING = (BIN_STAGING, BIN_PICKABLE_STAGING)
_SEVERITY = {status: n for n, status in enumerate(destino.STATUS_ORDER)}


def area_of(db, warehouse_id: int):
    return db.execute(
        text("SELECT warehouse_id, warehouse_code, warehouse_name, destino FROM warehouses "
             "WHERE warehouse_id = :w"),
        {"w": warehouse_id},
    ).fetchone()


def area_dict(db, area) -> dict[str, object]:
    cat = destino.catalogo(db)
    tipos = cat.tipos_da_area.get(area.destino, ())
    return {"warehouse_id": area.warehouse_id, "warehouse_code": area.warehouse_code,
            "warehouse_name": area.warehouse_name, "destino": area.destino,
            "label": cat.label(area.destino), "tipos": list(tipos),
            "tipo_labels": {t: cat.tipo_label(t) for t in tipos}}


def stock_index(db, area, *, q: str | None = None, tipo: str | None = None,
                status: str | None = None) -> list[dict[str, object]]:
    rows = db.execute(
        text(
            """
            WITH codes AS (
                SELECT material_code AS code FROM sap_materials WHERE destino = :d
                UNION
                SELECT sku FROM items WHERE destino = :d
            )
            SELECT c.code, i.item_id,
                   COALESCE(m.description, i.item_name) AS description,
                   COALESCE(m.uom, i.uom) AS uom,
                   COALESCE(m.tipo_material, i.tipo_material) AS tipo_material,
                   m.criticidade, m.estoque_minimo, m.ponto_reposicao, m.mrp,
                   m.status_material, m.valor_unitario, m.contrato, m.item_contrato,
                   COALESCE(s.on_hand, 0) AS quantity, COALESCE(s.allocated, 0) AS allocated,
                   CAST(FLOOR(EXTRACT(EPOCH FROM ph.updated_at)) AS BIGINT) AS photo_version
            FROM codes c
            LEFT JOIN sap_materials m ON m.material_code = c.code
            LEFT JOIN items i ON i.sku = c.code
            LEFT JOIN sea_material_photos ph ON ph.material_code = c.code
            LEFT JOIN (
                SELECT item_id, SUM(quantity_on_hand) AS on_hand,
                       SUM(quantity_allocated) AS allocated
                FROM inventory WHERE warehouse_id = :w GROUP BY item_id
            ) s ON s.item_id = i.item_id
            WHERE (CAST(:q AS TEXT) IS NULL
                   OR c.code ILIKE :q OR COALESCE(m.description, i.item_name) ILIKE :q)
              AND (CAST(:tipo AS TEXT) IS NULL
                   OR COALESCE(m.tipo_material, i.tipo_material) = :tipo)
            ORDER BY c.code
            """
        ),
        {"d": area.destino, "w": area.warehouse_id,
         "q": f"%{q}%" if q else None, "tipo": tipo},
    ).fetchall()
    result = []
    for r in rows:
        quantity = int(r.quantity)
        row_status = destino.stock_status(quantity, r.estoque_minimo, r.ponto_reposicao)
        if status and row_status != status:
            continue
        unit = float(r.valor_unitario) if r.valor_unitario is not None else None
        result.append({
            "code": r.code, "item_id": r.item_id, "description": r.description,
            "tipo_material": r.tipo_material, "criticidade": r.criticidade,
            "quantity": quantity, "allocated": int(r.allocated),
            "estoque_minimo": r.estoque_minimo, "ponto_reposicao": r.ponto_reposicao,
            "uom": r.uom, "mrp": r.mrp, "status_material": r.status_material,
            "status": row_status,
            "valor_unitario": unit,
            "valor_bruto": (round(unit * max((r.ponto_reposicao or 0) - quantity, 0), 2)
                            if unit is not None else None),
            "valor_estoque": round(unit * quantity, 2) if unit is not None else None,
            "contrato": r.contrato, "item_contrato": r.item_contrato,
            "photo_version": r.photo_version,
        })
    return result


def summary(rows: list[dict[str, object]]) -> dict[str, object]:
    by_status = {status: 0 for status in destino.STATUS_ORDER}
    for r in rows:
        by_status[r["status"]] += 1
    return {
        "materials": len(rows),
        "units": sum(r["quantity"] for r in rows),
        "stock_value": round(sum(r["valor_estoque"] or 0 for r in rows), 2),
        "vlr_brt_total": round(sum(r["valor_bruto"] or 0 for r in rows), 2),
        "unpriced": sum(1 for r in rows if r["valor_unitario"] is None and r["quantity"] > 0),
        "by_status": by_status,
    }


def to_replenish(rows: list[dict[str, object]], limit: int = 10) -> list[dict[str, object]]:
    pending = [r for r in rows if r["status"] != destino.STATUS_NORMAL]
    pending.sort(key=lambda r: (_SEVERITY[r["status"]], r["code"]))
    return pending[:limit]


def awaiting_storage(db, area) -> dict[str, int]:
    row = db.execute(
        text(
            """
            SELECT COALESCE(SUM(inv.quantity_on_hand), 0) AS units,
                   COUNT(DISTINCT inv.lot_number) AS ots,
                   COUNT(DISTINCT inv.item_id) AS materials
            FROM inventory inv
            JOIN bins b ON b.bin_id = inv.bin_id
            JOIN items i ON i.item_id = inv.item_id
            WHERE b.bin_type IN :staging AND inv.quantity_on_hand > 0 AND i.destino = :d
            """
        ).bindparams(bindparam("staging", expanding=True)),
        {"staging": list(_STAGING), "d": area.destino},
    ).fetchone()
    return {"units": int(row.units), "ots": int(row.ots), "materials": int(row.materials)}
