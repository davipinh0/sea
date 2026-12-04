from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import text

ORDEM = "ORDEM"
SALA_EPI = "SALA_EPI"
FERRAMENTARIA = "FERRAMENTARIA"
FERRAMENTA = "FERRAMENTA"


@dataclass(frozen=True)
class Catalogo:

    areas: dict[str, str]
    tipos: dict[str, str]
    tipos_da_area: dict[str, tuple[str, ...]]

    def label(self, destino: str) -> str:
        return self.areas.get(destino, destino)

    def tipo_label(self, tipo: str) -> str:
        return self.tipos.get(tipo, tipo)


_CACHE_KEY = "sea_destino_catalogo"


def catalogo(db) -> Catalogo:
    cached = db.info.get(_CACHE_KEY)
    if cached is not None:
        return cached
    areas = {r.codigo: r.nome for r in db.execute(
        text("SELECT codigo, nome FROM sea_area_tipos ORDER BY (codigo = 'ORDEM') DESC, "
             "criado_em, codigo"))}
    tipos = {r.codigo: r.nome for r in db.execute(
        text("SELECT codigo, nome FROM sea_tipos_material ORDER BY criado_em, codigo"))}
    por_area: dict[str, list[str]] = {}
    for r in db.execute(text("SELECT area, tipo FROM sea_area_tipo_materiais "
                             "ORDER BY area, posicao, tipo")):
        por_area.setdefault(r.area, []).append(r.tipo)
    result = Catalogo(areas=areas, tipos=tipos,
                      tipos_da_area={a: tuple(t) for a, t in por_area.items()})
    db.info[_CACHE_KEY] = result
    return result


def esquecer(db) -> None:
    db.info.pop(_CACHE_KEY, None)


def label(db, destino: str) -> str:
    return catalogo(db).label(destino)


STATUS_ZERADO = "ZERADO"
STATUS_CRITICO = "CRITICO"
STATUS_REPOR = "REPOR"
STATUS_NORMAL = "NORMAL"
STATUS_ORDER = (STATUS_ZERADO, STATUS_CRITICO, STATUS_REPOR, STATUS_NORMAL)


_DESTINO_ALIASES = {"SALA DE EPI": SALA_EPI, "EPI": SALA_EPI}
_TIPO_ALIASES = {"INSUMOS": "INSUMO", "CONSUMIVEIS": "CONSUMIVEL", "FERRAMENTAS": FERRAMENTA}


def _plain(value: str) -> str:
    text = " ".join(value.split()).upper()
    return (text.replace("Í", "I").replace("É", "E").replace("Ê", "E").replace("Á", "A")
            .replace("Ã", "A").replace("Ç", "C").replace("Ó", "O").replace("Ô", "O")
            .replace("Õ", "O").replace("Ú", "U").replace("Â", "A").replace("À", "A"))


def _lookup(value: str, names: dict[str, str], aliases: dict[str, str]) -> str:
    plain = _plain(value)
    by_name = {_plain(nome): codigo for codigo, nome in names.items()}
    for candidate in (plain, plain.replace("_", " "), plain.replace(" ", "_")):
        if candidate in names:
            return candidate
        if candidate in by_name:
            return by_name[candidate]
        if candidate in aliases:
            return aliases[candidate]
    return plain


def parse_destino(db, value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    return _lookup(str(value), catalogo(db).areas, _DESTINO_ALIASES)


def parse_tipo(db, value: str | None) -> str | None:
    if value is None or not str(value).strip():
        return None
    return _lookup(str(value), catalogo(db).tipos, _TIPO_ALIASES)


def parse_code(value: str | None) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).upper()
    return None if text in ("", "-") else text


def stock_status(quantity: int, minimo: int | None, reposicao: int | None) -> str:
    if quantity <= 0:
        return STATUS_ZERADO
    if minimo is not None and quantity <= minimo:
        return STATUS_CRITICO
    if reposicao is not None and quantity <= reposicao:
        return STATUS_REPOR
    return STATUS_NORMAL


def problem(db, destino: str | None, tipo: str | None) -> str | None:
    destino = destino or ORDEM
    cat = catalogo(db)
    if destino not in cat.areas:
        return f"Destino inválido: {destino}."
    if destino == ORDEM:
        return ("Material de ordem não tem tipo: deixe o tipo em branco."
                if tipo else None)
    allowed = cat.tipos_da_area.get(destino, ())
    names = ", ".join(cat.tipo_label(t) for t in allowed)
    area = cat.label(destino)
    if not tipo:
        return f"Informe o tipo do material da {area}: {names}."
    if tipo not in allowed:
        return f"Na {area} o tipo é {names}; {cat.tipo_label(tipo)} não vale."
    return None


def classify_by_category(db, *, item_id: int | None = None, sku: str | None = None) -> None:
    db.execute(
        text(
            """
            UPDATE items SET destino = 'SALA_EPI', tipo_material = 'EPI'
            WHERE (item_id = :id OR sku = :sku) AND destino = 'ORDEM'
              AND UPPER(TRIM(category)) = 'EPI'
            """
        ),
        {"id": item_id, "sku": sku},
    )
    db.execute(
        text(
            """
            UPDATE sap_materials m SET destino = 'SALA_EPI', tipo_material = 'EPI'
            FROM items i
            WHERE (i.item_id = :id OR i.sku = :sku) AND i.destino = 'SALA_EPI'
              AND UPPER(TRIM(i.category)) = 'EPI'
              AND m.material_code = i.sku AND m.destino = 'ORDEM'
            """
        ),
        {"id": item_id, "sku": sku},
    )


def order_type_sql(line: str = "l", po: str = "p", item: str = "i") -> str:
    return (f"CASE WHEN {item}.destino = '{ORDEM}' "
            f"THEN COALESCE({line}.service_order_type, {po}.order_type) END")


def order_number_sql(line: str = "l", po: str = "p", item: str = "i", *,
                     ot_fallback: bool = True) -> str:
    parts = [f"{line}.service_order_number", f"{po}.service_order_number"]
    if ot_fallback:
        parts.append(f"{po}.po_number")
    return f"CASE WHEN {item}.destino = '{ORDEM}' THEN COALESCE({', '.join(parts)}) END"
