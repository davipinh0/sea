from __future__ import annotations

import re
import unicodedata
import uuid

from sqlalchemy import text

from constants import BIN_PICKABLE, BIN_STAGING
from services import destino
from services.audit_service import write_audit_log

ACTION_AREA = "AREA_TIPO_CRIADA"
ACTION_TIPO = "TIPO_MATERIAL_CRIADO"
DEFAULT_TZ = "America/Sao_Paulo"


class AreaError(Exception):
    def __init__(self, message: str, status: int = 409, field: str | None = None):
        super().__init__(message)
        self.status = status
        self.field = field


def _code_from_name(nome: str) -> str:
    plain = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().upper()
    code = re.sub(r"[^A-Z0-9]+", "_", plain).strip("_")[:20].rstrip("_")
    if not code or not code[0].isalpha():
        code = f"T_{code}"[:20].rstrip("_")
    return code


def listing(db) -> dict[str, object]:
    cat = destino.catalogo(db)
    locais: dict[str, list[dict[str, object]]] = {}
    for r in db.execute(text(
            "SELECT warehouse_id, warehouse_code, warehouse_name, destino FROM warehouses "
            "WHERE destino <> :ordem AND is_active = TRUE ORDER BY warehouse_code"),
            {"ordem": destino.ORDEM}):
        locais.setdefault(r.destino, []).append(
            {"warehouse_id": r.warehouse_id, "warehouse_code": r.warehouse_code,
             "warehouse_name": r.warehouse_name})
    return {
        "areas": [{"codigo": c, "nome": n, "tipos": list(cat.tipos_da_area.get(c, ())),
                   "locais": locais.get(c, [])}
                  for c, n in cat.areas.items() if c != destino.ORDEM],
        "tipos": [{"codigo": c, "nome": n, "emprestimo": c == destino.FERRAMENTA}
                  for c, n in cat.tipos.items()],
    }


def create_tipo(db, nome: str, *, username: str) -> dict[str, object]:
    nome = " ".join(nome.split())
    codigo = _code_from_name(nome)
    if len(codigo) < 2:
        raise AreaError("Use um nome com pelo menos duas letras.", status=400, field="nome")
    clash = db.execute(
        text("SELECT nome FROM sea_tipos_material WHERE codigo = :c OR LOWER(nome) = LOWER(:n)"),
        {"c": codigo, "n": nome},
    ).scalar()
    if clash is not None:
        raise AreaError(f"Já existe o tipo de material {clash}.", field="nome")
    db.execute(text("INSERT INTO sea_tipos_material (codigo, nome, criado_por) "
                    "VALUES (:c, :n, :u)"), {"c": codigo, "n": nome, "u": username})
    write_audit_log(db, ACTION_TIPO, "TIPO_MATERIAL", 0, username, None,
                    details={"codigo": codigo, "nome": nome})
    destino.esquecer(db)
    return {"codigo": codigo, "nome": nome, "emprestimo": codigo == destino.FERRAMENTA}


def create_area(db, *, codigo: str, nome: str, tipos: list[str], endereco: str | None,
                username: str) -> dict[str, object]:
    nome = " ".join(nome.split())
    cat = destino.catalogo(db)
    if codigo in cat.areas or db.execute(
            text("SELECT 1 FROM warehouses WHERE UPPER(warehouse_code) = :c"),
            {"c": codigo}).first():
        raise AreaError(f"O código {codigo} já está em uso.", field="codigo")
    if any(n.lower() == nome.lower() for n in cat.areas.values()):
        raise AreaError(f"Já existe uma área chamada {nome}.", field="nome")
    unknown = [t for t in tipos if t not in cat.tipos]
    if unknown:
        raise AreaError(f"Tipo de material não cadastrado: {', '.join(unknown)}.", status=400,
                        field="tipos")

    db.execute(text("INSERT INTO sea_area_tipos (codigo, nome, criado_por) VALUES (:c, :n, :u)"),
               {"c": codigo, "n": nome, "u": username})
    for pos, tipo in enumerate(tipos):
        db.execute(text("INSERT INTO sea_area_tipo_materiais (area, tipo, posicao) "
                        "VALUES (:a, :t, :p)"), {"a": codigo, "t": tipo, "p": pos})
    tz = db.execute(text("SELECT timezone FROM warehouses WHERE destino <> :ordem "
                         "ORDER BY warehouse_id LIMIT 1"), {"ordem": destino.ORDEM}).scalar()
    warehouse_id = db.execute(
        text("INSERT INTO warehouses (warehouse_code, warehouse_name, address, timezone, destino) "
             "VALUES (:c, :n, :a, :tz, :c) RETURNING warehouse_id"),
        {"c": codigo, "n": nome, "a": endereco, "tz": tz or DEFAULT_TZ},
    ).scalar()
    for zone_code, zone_name, zone_type, bin_code, bin_type, description in (
            ("RECEB", "Área de recebimento", "RECEIVING", f"{codigo}-RECEB", BIN_STAGING,
             "Área de recebimento (aguardando armazenagem)"),
            ("ESTQ", nome, "STORAGE", codigo, BIN_PICKABLE, f"{nome} (endereço geral)")):
        zone_id = db.execute(
            text("INSERT INTO zones (warehouse_id, zone_code, zone_name, zone_type) "
                 "VALUES (:w, :c, :n, :t) RETURNING zone_id"),
            {"w": warehouse_id, "c": zone_code, "n": zone_name[:100], "t": zone_type},
        ).scalar()
        db.execute(
            text("INSERT INTO bins (zone_id, warehouse_id, bin_code, bin_barcode, bin_type, "
                 "description, external_id) VALUES (:z, :w, :c, :c, :t, :d, :e)"),
            {"z": zone_id, "w": warehouse_id, "c": bin_code, "t": bin_type,
             "d": description[:200], "e": str(uuid.uuid4())},
        )
    result = {"codigo": codigo, "nome": nome, "tipos": tipos,
              "locais": [{"warehouse_id": warehouse_id, "warehouse_code": codigo,
                          "warehouse_name": nome}]}
    write_audit_log(db, ACTION_AREA, "WAREHOUSE", warehouse_id, username, warehouse_id,
                    details=result)
    destino.esquecer(db)
    return result
