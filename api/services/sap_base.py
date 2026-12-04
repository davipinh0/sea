from __future__ import annotations

from pydantic import ValidationError
from sqlalchemy import text

from schemas.sap_base import SapMaterialRow, SapOrderRow, SapReservationRow
from services import destino
from services.ot_source import OtData, OtMaterialData

IMPORT_KINDS = ("ordens", "materiais", "reservas")
MAX_IMPORT_ROWS = 5000

_HEADER_FIELDS = (
    "reservation_number", "requester_name", "needed_date", "department",
    "pickup_location", "unload_location",
)


def _items(db, ot_number: str):
    return db.execute(
        text(
            """
            SELECT CASE WHEN m.destino = 'ORDEM' THEN ri.order_number END AS order_number,
                   CASE WHEN m.destino = 'ORDEM' THEN o.order_type END AS order_type,
                   ri.material_code, m.description, m.destino, m.tipo_material,
                   ri.quantity, COALESCE(ri.uom, m.uom) AS uom, ri.lot_number,
                   m.pack_weight_kg
            FROM sap_reservation_items ri
            LEFT JOIN sap_orders o ON o.order_number = ri.order_number
            JOIN sap_materials m ON m.material_code = ri.material_code
            WHERE ri.ot_number = :ot
            ORDER BY ri.order_number NULLS LAST, ri.material_code
            """
        ),
        {"ot": ot_number},
    ).fetchall()


def lookup(db, ot_code: str) -> OtData | None:
    head = db.execute(
        text(
            """
            SELECT ot_number, reservation_number, requester_name, needed_date,
                   department, pickup_location, unload_location
            FROM sap_reservations WHERE ot_number = :ot
            """
        ),
        {"ot": ot_code},
    ).fetchone()
    if head is None:
        return None
    items = _items(db, head.ot_number)
    if not items:
        return None
    with_order = [i for i in items if i.destino == destino.ORDEM]
    orders = {(i.order_type, i.order_number) for i in with_order}
    return OtData(
        ot_code=head.ot_number,
        barcode=head.ot_number,
        reservation_number=head.reservation_number,
        needed_date=head.needed_date.isoformat() if head.needed_date else None,
        department=head.department,
        pickup_location=head.pickup_location,
        unload_location=head.unload_location,
        requester_name=head.requester_name,
        service_order_type=with_order[0].order_type if with_order else None,
        service_order_number=with_order[0].order_number if len(orders) == 1 else None,
        materials=tuple(
            OtMaterialData(
                material_code=i.material_code, description=i.description,
                quantity=i.quantity, uom=i.uom, lot_number=i.lot_number,
                pack_weight_kg=i.pack_weight_kg,
                service_order_type=i.order_type, service_order_number=i.order_number,
                destino=i.destino, tipo_material=i.tipo_material,
            )
            for i in items
        ),
    )


def summary(db) -> dict[str, int]:
    row = db.execute(
        text(
            """
            SELECT (SELECT COUNT(*) FROM sap_orders) AS orders,
                   (SELECT COUNT(*) FROM sap_materials) AS materials,
                   (SELECT COUNT(*) FROM sap_reservations) AS reservations
            """
        )
    ).fetchone()
    return {"orders": row.orders, "materials": row.materials, "reservations": row.reservations}


def list_reservations(db, q: str = "", limit: int = 200) -> list[dict]:
    params: dict[str, object] = {"limit": limit}
    where = ""
    if q:
        where = """
            WHERE r.ot_number ILIKE :q OR r.reservation_number ILIKE :q
               OR r.requester_name ILIKE :q
               OR EXISTS (SELECT 1 FROM sap_reservation_items x
                          WHERE x.ot_number = r.ot_number
                            AND (x.order_number ILIKE :q OR x.material_code ILIKE :q))
        """
        params["q"] = f"%{q}%"
    heads = db.execute(
        text(
            f"""
            SELECT r.ot_number, r.reservation_number, r.requester_name, r.needed_date,
                   r.department,
                   EXISTS (SELECT 1 FROM purchase_orders p
                           WHERE p.po_number = r.ot_number) AS registered
            FROM sap_reservations r
            {where}
            ORDER BY registered, r.ot_number
            LIMIT :limit
            """
        ),
        params,
    ).fetchall()
    result = []
    for h in heads:
        result.append({
            "ot": h.ot_number, "reservation_number": h.reservation_number,
            "requester_name": h.requester_name,
            "needed_date": h.needed_date.isoformat() if h.needed_date else None,
            "department": h.department, "registered": h.registered,
            "materials": [
                {"service_order_number": i.order_number, "service_order_type": i.order_type,
                 "material_code": i.material_code, "description": i.description,
                 "destino": i.destino, "tipo_material": i.tipo_material,
                 "quantity": i.quantity, "uom": i.uom, "lot_number": i.lot_number}
                for i in _items(db, h.ot_number)
            ],
        })
    return result


class CatalogError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


INDEX_FIELDS = ("criticidade", "estoque_minimo", "ponto_reposicao", "mrp", "status_material",
                "valor_unitario", "contrato", "item_contrato")
_MATERIAL_COLUMNS = ("material_code, description, uom, pack_weight_kg, destino, tipo_material, "
                     + ", ".join(INDEX_FIELDS)
                     + ", (SELECT CAST(FLOOR(EXTRACT(EPOCH FROM p.updated_at)) AS BIGINT) "
                       "FROM sea_material_photos p "
                       "WHERE p.material_code = sap_materials.material_code) AS photo_version")


def _money(value) -> float | None:
    return float(value) if value is not None else None


def _material_dict(row) -> dict[str, object]:
    return {"material_code": row.material_code, "description": row.description,
            "uom": row.uom, "pack_weight_kg": row.pack_weight_kg,
            "destino": row.destino, "tipo_material": row.tipo_material,
            "criticidade": row.criticidade, "estoque_minimo": row.estoque_minimo,
            "ponto_reposicao": row.ponto_reposicao, "mrp": row.mrp,
            "status_material": row.status_material,
            "valor_unitario": _money(row.valor_unitario), "contrato": row.contrato,
            "item_contrato": row.item_contrato,
            "photo_version": getattr(row, "photo_version", None)}


def list_materials(db, q: str = "", page: int = 1, per_page: int = 50,
                   material_destino: str | None = None) -> dict[str, object]:
    params: dict[str, object] = {"limit": per_page, "offset": (page - 1) * per_page}
    conditions = []
    if q:
        conditions.append("(material_code ILIKE :q OR description ILIKE :q)")
        params["q"] = f"%{q}%"
    if material_destino:
        conditions.append("destino = :destino")
        params["destino"] = material_destino
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    total = db.execute(text(f"SELECT COUNT(*) FROM sap_materials {where}"), params).scalar()
    rows = db.execute(
        text(
            f"""
            SELECT {_MATERIAL_COLUMNS} FROM sap_materials
            {where} ORDER BY material_code LIMIT :limit OFFSET :offset
            """
        ),
        params,
    ).fetchall()
    return {"materials": [_material_dict(r) for r in rows], "total": total, "page": page,
            "per_page": per_page, "pages": max(1, -(-total // per_page))}


def find_material(db, code: str) -> dict[str, object] | None:
    row = db.execute(
        text(f"SELECT {_MATERIAL_COLUMNS} FROM sap_materials WHERE material_code = :c"),
        {"c": code},
    ).fetchone()
    if row is not None:
        return {**_material_dict(row), "source": "cadastro"}
    row = db.execute(
        text("SELECT sku AS material_code, item_name AS description, uom, pack_weight_kg, "
             "destino, tipo_material, NULL AS criticidade, NULL AS estoque_minimo, "
             "NULL AS ponto_reposicao, NULL AS mrp, NULL AS status_material, "
             "NULL AS valor_unitario, NULL AS contrato, NULL AS item_contrato "
             "FROM items WHERE sku = :c"),
        {"c": code},
    ).fetchone()
    return {**_material_dict(row), "source": "estoque"} if row is not None else None


def _index_values(data: dict, current=None) -> dict[str, object]:
    values = {f: data[f] if f in data else (getattr(current, f) if current is not None else None)
              for f in INDEX_FIELDS}
    for f, limit in (("criticidade", 20), ("status_material", 10)):
        values[f] = destino.parse_code(values[f])
        if values[f] is not None and len(values[f]) > limit:
            raise CatalogError(f"O código de {f.replace('_material', '')} tem no máximo "
                               f"{limit} caracteres.", status=400)
    for f in ("mrp", "contrato", "item_contrato"):
        values[f] = str(values[f]).strip() or None if values[f] is not None else None
        if values[f] == "-":
            values[f] = None
    minimo, reposicao = values["estoque_minimo"], values["ponto_reposicao"]
    if minimo is not None and reposicao is not None and reposicao < minimo:
        raise CatalogError("O ponto de reposição não pode ser menor que o estoque mínimo.",
                           status=400)
    return values


def _clean_material(db, data: dict, current=None) -> dict[str, object]:
    uom = (data.get("uom") or "").strip().upper() or None
    pack = data.get("pack_weight_kg")
    if data.get("destino"):
        material_destino, tipo = data["destino"], data.get("tipo_material") or None
    elif current is not None:
        material_destino, tipo = current.destino, current.tipo_material
    else:
        material_destino, tipo = destino.ORDEM, data.get("tipo_material") or None
    problem = destino.problem(db, material_destino, tipo)
    if problem:
        raise CatalogError(problem, status=400)
    return {"description": data["description"].strip(), "uom": uom,
            "pack_weight_kg": pack if uom == "KG" else None,
            "destino": material_destino, "tipo_material": tipo,
            **_index_values(data, current)}


def _sync_stock_material(db, code: str, clean: dict) -> None:
    db.execute(
        text("UPDATE items SET pack_weight_kg = :pack_weight_kg, uom = COALESCE(:uom, uom), "
             "destino = :destino, tipo_material = :tipo_material WHERE sku = :c"),
        {"c": code, "pack_weight_kg": clean["pack_weight_kg"], "uom": clean["uom"],
         "destino": clean["destino"], "tipo_material": clean["tipo_material"]},
    )


def _public(clean: dict) -> dict[str, object]:
    return {**clean, "valor_unitario": _money(clean["valor_unitario"])}


_WRITE_COLUMNS = ("description", "uom", "pack_weight_kg", "destino", "tipo_material",
                  *INDEX_FIELDS)


def create_material(db, data: dict) -> dict[str, object]:
    code = data["material_code"].strip()
    clean = _clean_material(db, data)
    existing = db.execute(text("SELECT destino FROM sap_materials WHERE material_code = :c"),
                          {"c": code}).fetchone()
    if existing:
        where = ("de materiais de ordem" if existing.destino == destino.ORDEM
                 else f"da {destino.label(db, existing.destino)}")
        raise CatalogError(f"O material {code} já está no cadastro {where}.")
    db.execute(
        text(f"INSERT INTO sap_materials (material_code, {', '.join(_WRITE_COLUMNS)}) "
             f"VALUES (:c, {', '.join(':' + c for c in _WRITE_COLUMNS)})"),
        {"c": code, **clean},
    )
    _sync_stock_material(db, code, clean)
    return {"material_code": code, **_public(clean)}


def update_material(db, code: str, data: dict) -> dict[str, object]:
    current = db.execute(
        text(f"SELECT destino, tipo_material, {', '.join(INDEX_FIELDS)} FROM sap_materials "
             "WHERE material_code = :c"),
        {"c": code},
    ).fetchone()
    if current is None:
        raise CatalogError(f"O material {code} não está no cadastro.", status=404)
    clean = _clean_material(db, data, current)
    db.execute(
        text(f"UPDATE sap_materials SET {', '.join(f'{c} = :{c}' for c in _WRITE_COLUMNS)}, "
             "updated_at = NOW() WHERE material_code = :c"),
        {"c": code, **clean},
    )
    _sync_stock_material(db, code, clean)
    return {"material_code": code, **_public(clean)}


def delete_material(db, code: str) -> None:
    if db.execute(text("SELECT 1 FROM sap_materials WHERE material_code = :c"),
                  {"c": code}).fetchone() is None:
        raise CatalogError(f"O material {code} não está no cadastro.", status=404)
    used = db.execute(
        text("SELECT string_agg(DISTINCT ot_number, ', ') FROM sap_reservation_items "
             "WHERE material_code = :c"),
        {"c": code},
    ).scalar()
    if used:
        raise CatalogError(
            f"O material {code} está em OT(s) da base do SAP ({used}) e não pode ser excluído."
        )
    db.execute(text("DELETE FROM sap_materials WHERE material_code = :c"), {"c": code})


def create_reservation(db, data: dict) -> dict[str, object]:
    ot = data["ot_number"].strip()
    if db.execute(text("SELECT 1 FROM sap_reservations WHERE ot_number = :ot"),
                  {"ot": ot}).fetchone():
        raise CatalogError(f"A OT {ot} já está na base do SAP.")
    if db.execute(text("SELECT 1 FROM purchase_orders WHERE po_number = :ot OR po_barcode = :ot"),
                  {"ot": ot}).fetchone():
        raise CatalogError(f"A OT {ot} já foi registrada no SEA.")
    codes = [m["material_code"].strip() for m in data["materials"]]
    if len(set(codes)) != len(codes):
        raise CatalogError("O mesmo material aparece mais de uma vez na OT.", status=400)

    db.execute(
        text(
            f"""
            INSERT INTO sap_reservations (ot_number, {', '.join(_HEADER_FIELDS)})
            VALUES (:ot, {', '.join(':' + f for f in _HEADER_FIELDS)})
            """
        ),
        {"ot": ot, **{f: data.get(f) for f in _HEADER_FIELDS}},
    )
    for m in data["materials"]:
        code = m["material_code"].strip()
        material = db.execute(
            text("SELECT uom, destino FROM sap_materials WHERE material_code = :c"), {"c": code}
        ).fetchone()
        if material is None:
            raise CatalogError(
                f"O material {code} não está no cadastro de materiais. "
                "Cadastre-o em Sistema > Cadastro de materiais.",
                status=400,
            )
        if material.destino != destino.ORDEM:
            db.execute(
                text(
                    """
                    INSERT INTO sap_reservation_items
                        (ot_number, order_number, material_code, quantity, uom)
                    VALUES (:ot, NULL, :c, :q, :u)
                    """
                ),
                {"ot": ot, "c": code, "q": m["quantity"],
                 "u": (m.get("uom") or "").strip().upper() or None},
            )
            continue
        order = (m.get("order_number") or "").strip()
        if not order or not m.get("order_type"):
            raise CatalogError(
                f"Informe a ordem e o tipo (PM11 ou PM12) do material {code}: ele é material "
                "de ordem.", status=400,
            )
        known = db.execute(
            text("SELECT order_type FROM sap_orders WHERE order_number = :n"), {"n": order}
        ).fetchone()
        if known is None:
            db.execute(
                text("INSERT INTO sap_orders (order_number, order_type) VALUES (:n, :t)"),
                {"n": order, "t": m["order_type"]},
            )
        elif known.order_type != m["order_type"]:
            raise CatalogError(
                f"A ordem {order} está na base como {known.order_type}, não {m['order_type']}.",
                status=400,
            )
        db.execute(
            text(
                """
                INSERT INTO sap_reservation_items
                    (ot_number, order_number, material_code, quantity, uom)
                VALUES (:ot, :n, :c, :q, :u)
                """
            ),
            {"ot": ot, "n": order, "c": code, "q": m["quantity"],
             "u": (m.get("uom") or "").strip().upper() or None},
        )
    return {"ot": ot, "materials": len(codes)}


class _RowError(Exception):
    pass


def _import_order(db, row: SapOrderRow) -> None:
    db.execute(
        text(
            """
            INSERT INTO sap_orders (order_number, order_type, description)
            VALUES (:n, :t, :d)
            ON CONFLICT (order_number) DO UPDATE
            SET order_type = EXCLUDED.order_type, description = EXCLUDED.description,
                updated_at = NOW()
            """
        ),
        {"n": row.order_number, "t": row.order_type, "d": row.description},
    )


def _import_material(db, row: SapMaterialRow) -> None:
    material_destino = destino.parse_destino(db, row.destino)
    tipo = destino.parse_tipo(db, row.tipo_material)
    if material_destino is None and tipo is not None:
        raise _RowError("Informe o destino junto com o tipo do material.")
    if material_destino is not None:
        problem = destino.problem(db, material_destino, tipo)
        if problem:
            raise _RowError(problem)
    try:
        index = _index_values({f: getattr(row, f) for f in INDEX_FIELDS
                               if getattr(row, f) is not None})
    except CatalogError as exc:
        raise _RowError(str(exc)) from None
    current = db.execute(
        text("SELECT estoque_minimo, ponto_reposicao FROM sap_materials WHERE material_code = :c"),
        {"c": row.material_code},
    ).fetchone()
    if current is not None:
        minimo = (index["estoque_minimo"] if row.estoque_minimo is not None
                  else current.estoque_minimo)
        reposicao = (index["ponto_reposicao"] if row.ponto_reposicao is not None
                     else current.ponto_reposicao)
        if minimo is not None and reposicao is not None and reposicao < minimo:
            raise _RowError("O ponto de reposição não pode ser menor que o estoque mínimo.")
    keep = ", ".join(f"{f} = COALESCE(EXCLUDED.{f}, sap_materials.{f})" for f in INDEX_FIELDS)
    saved = db.execute(
        text(
            f"""
            INSERT INTO sap_materials (material_code, description, uom, pack_weight_kg,
                                       destino, tipo_material, {', '.join(INDEX_FIELDS)})
            VALUES (:c, :d, :u, :p, COALESCE(:dest, 'ORDEM'), :tipo,
                    {', '.join(':' + f for f in INDEX_FIELDS)})
            ON CONFLICT (material_code) DO UPDATE
            SET description = EXCLUDED.description, uom = EXCLUDED.uom,
                -- a sheet without the column keeps the box weight already set
                pack_weight_kg = COALESCE(EXCLUDED.pack_weight_kg, sap_materials.pack_weight_kg),
                destino = COALESCE(:dest, sap_materials.destino),
                tipo_material = CASE WHEN CAST(:dest AS VARCHAR) IS NULL
                                     THEN sap_materials.tipo_material ELSE :tipo END,
                {keep},
                updated_at = NOW()
            RETURNING uom, pack_weight_kg, destino, tipo_material
            """
        ),
        {"c": row.material_code, "d": row.description, "u": row.uom,
         "p": row.pack_weight_kg if (row.uom or "").strip().upper() == "KG" else None,
         "dest": material_destino, "tipo": tipo, **index},
    ).fetchone()
    if saved.pack_weight_kg and (saved.uom or "").strip().upper() == "KG":
        db.execute(
            text("UPDATE items SET pack_weight_kg = :p, uom = COALESCE(:u, uom) WHERE sku = :c"),
            {"c": row.material_code, "p": saved.pack_weight_kg, "u": saved.uom},
        )
    if material_destino is not None:
        db.execute(
            text("UPDATE items SET destino = :dest, tipo_material = :tipo WHERE sku = :c"),
            {"c": row.material_code, "dest": saved.destino, "tipo": saved.tipo_material},
        )


def _import_reservation(db, row: SapReservationRow) -> None:
    material = db.execute(text("SELECT destino FROM sap_materials WHERE material_code = :c"),
                          {"c": row.material_code}).fetchone()
    if material is None:
        raise _RowError(
            f"O material {row.material_code} não está na base. Importe os materiais antes."
        )
    order_number = row.order_number if material.destino == destino.ORDEM else None
    if material.destino == destino.ORDEM:
        if not order_number:
            raise _RowError(
                f"Informe a ordem do material {row.material_code}: ele é material de ordem."
            )
        if db.execute(text("SELECT 1 FROM sap_orders WHERE order_number = :n"),
                      {"n": order_number}).fetchone() is None:
            raise _RowError(f"A ordem {order_number} não está na base. Importe as ordens antes.")
    other = db.execute(
        text(
            "SELECT order_number FROM sap_reservation_items "
            "WHERE ot_number = :ot AND material_code = :c AND order_number <> :n"
        ),
        {"ot": row.ot_number, "c": row.material_code, "n": order_number},
    ).scalar() if order_number else None
    if other:
        raise _RowError(
            f"O material {row.material_code} já está na OT {row.ot_number} pela ordem {other}. "
            "O SEA mantém um registro por material em cada OT."
        )
    header = {f: getattr(row, f) for f in _HEADER_FIELDS}
    db.execute(
        text(
            f"""
            INSERT INTO sap_reservations (ot_number, {', '.join(_HEADER_FIELDS)})
            VALUES (:ot, {', '.join(':' + f for f in _HEADER_FIELDS)})
            ON CONFLICT (ot_number) DO UPDATE
            SET {', '.join(f'{f} = COALESCE(EXCLUDED.{f}, sap_reservations.{f})'
                           for f in _HEADER_FIELDS)},
                updated_at = NOW()
            """
        ),
        {"ot": row.ot_number, **header},
    )
    db.execute(
        text(
            """
            INSERT INTO sap_reservation_items
                (ot_number, order_number, material_code, quantity, uom, lot_number)
            VALUES (:ot, :n, :c, :q, :u, :lot)
            ON CONFLICT (ot_number, material_code) DO UPDATE
            SET quantity = EXCLUDED.quantity, uom = EXCLUDED.uom,
                lot_number = EXCLUDED.lot_number, order_number = EXCLUDED.order_number
            """
        ),
        {"ot": row.ot_number, "n": order_number, "c": row.material_code,
         "q": row.quantity, "u": row.uom, "lot": row.lot_number},
    )


_IMPORTERS = {
    "ordens": (SapOrderRow, _import_order),
    "materiais": (SapMaterialRow, _import_material),
    "reservas": (SapReservationRow, _import_reservation),
}


def import_rows(db, kind: str, records: list) -> dict[str, object]:
    schema, importer = _IMPORTERS[kind]
    imported, errors = 0, []
    for idx, rec in enumerate(records, 1):
        try:
            row = schema(**(rec if isinstance(rec, dict) else {}))
        except ValidationError as exc:
            first = exc.errors()[0]
            column = ".".join(str(p) for p in first.get("loc", ()))
            errors.append({"row": idx, "error": f"coluna {column}: valor ausente ou inválido"})
            continue
        try:
            importer(db, row)
        except _RowError as exc:
            errors.append({"row": idx, "error": str(exc)})
            continue
        imported += 1
    return {"total": len(records), "imported": imported, "skipped": len(errors),
            "errors": errors}


ACTION_SAP_SYNC = "SAP_ORDEM_SINCRONIZADA"


def sync_order(db, data: dict, username: str) -> dict[str, object]:
    from services.audit_service import write_audit_log

    number = data["ordem"]
    db.execute(
        text(
            """
            INSERT INTO sap_orders (order_number, order_type, description)
            VALUES (:n, :t, :d)
            ON CONFLICT (order_number) DO UPDATE
            SET order_type = EXCLUDED.order_type, description = EXCLUDED.description,
                updated_at = NOW()
            """
        ),
        {"n": number, "t": (data.get("tipo") or "")[:4] or None,
         "d": (data.get("descricao") or "")[:200] or None},
    )
    new_materials = 0
    seen = set()
    for c in data.get("componentes", []):
        code = c.get("material")
        if code and code not in seen:
            seen.add(code)
            new_materials += db.execute(
                text(
                    """
                    INSERT INTO sap_materials (material_code, description, uom)
                    VALUES (:c, :d, :u) ON CONFLICT (material_code) DO NOTHING
                    """
                ),
                {"c": code[:50], "d": (c.get("descricao") or code)[:200],
                 "u": (c.get("unidade") or "")[:10] or None},
            ).rowcount
        db.execute(
            text(
                """
                INSERT INTO sap_order_components
                    (order_number, operation, component, reservation, reservation_item,
                     material_code, description, quantity, uom, plant, storage_location,
                     requirement_date, finally_issued, synced_at)
                VALUES (:n, :op, :comp, :res, :item, :mat, :d, :q, :u, :plant, :sloc,
                        CAST(:date AS DATE), :final, NOW())
                ON CONFLICT (order_number, operation, component) DO UPDATE
                SET reservation = EXCLUDED.reservation,
                    reservation_item = EXCLUDED.reservation_item,
                    material_code = EXCLUDED.material_code, description = EXCLUDED.description,
                    quantity = EXCLUDED.quantity, uom = EXCLUDED.uom, plant = EXCLUDED.plant,
                    storage_location = EXCLUDED.storage_location,
                    requirement_date = EXCLUDED.requirement_date,
                    finally_issued = EXCLUDED.finally_issued, synced_at = NOW()
                """
            ),
            {"n": number, "op": c.get("operacao") or "", "comp": c.get("componente") or "",
             "res": c.get("reserva"), "item": c.get("item_reserva"), "mat": code,
             "d": (c.get("descricao") or "")[:200] or None, "q": c.get("quantidade"),
             "u": (c.get("unidade") or "")[:10] or None, "plant": c.get("centro"),
             "sloc": c.get("deposito"), "date": c.get("data_necessidade"),
             "final": bool(c.get("baixa_final"))},
        )
    result = {"ordem": number, "tipo": data.get("tipo"), "componentes": len(data.get("componentes", [])),
              "materiais_novos": new_materials}
    write_audit_log(db, ACTION_SAP_SYNC, "SAP_ORDER", 0, username, None, details=result)
    return result


def order_of_reservation(db, reservation: str, material_code: str | None = None):
    return db.execute(
        text(
            """
            SELECT c.order_number, o.order_type FROM sap_order_components c
            LEFT JOIN sap_orders o ON o.order_number = c.order_number
            WHERE c.reservation = :r
              AND (CAST(:m AS VARCHAR) IS NULL OR c.material_code = :m)
            ORDER BY c.synced_at DESC LIMIT 1
            """
        ),
        {"r": reservation, "m": material_code},
    ).fetchone()
