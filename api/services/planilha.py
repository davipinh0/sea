from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

_BLANKS = {"", "-", "--", "—", "–"}
_EXCEL_EPOCH = date(1899, 12, 30)


class CellError(ValueError):
    pass


def key(name: object) -> str:
    plain = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain.lower()).split())


def normalize(record: dict) -> dict[str, object]:
    return {key(k): v for k, v in record.items() if not str(k).startswith("_")}


def get(row: dict[str, object], *names: str) -> object | None:
    for name in names:
        if name in row:
            return row[name]
    return None


def blank(value: object) -> bool:
    return value is None or str(value).strip() in _BLANKS


def text(value: object, label: str, limit: int) -> str | None:
    if blank(value):
        return None
    clean = " ".join(str(value).split())
    if len(clean) > limit:
        raise CellError(f"{label}: no máximo {limit} caracteres.")
    return clean


def code(value: object, label: str, limit: int) -> str | None:
    clean = text(value, label, limit)
    if clean is not None and re.fullmatch(r"\d+\.0+", clean):
        clean = clean.split(".")[0]
    return clean


def integer(value: object, label: str) -> int | None:
    if blank(value):
        return None
    if isinstance(value, bool):
        raise CellError(f"{label}: informe um número inteiro.")
    if isinstance(value, int):
        number = value
    else:
        raw = str(value).strip().replace(" ", "").strip("'\"")
        if re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
            raw = raw.replace(".", "")
        raw = raw.replace(",", ".")
        try:
            parsed = Decimal(raw)
        except InvalidOperation:
            raise CellError(f"{label}: informe um número inteiro.") from None
        if parsed != parsed.to_integral_value():
            raise CellError(f"{label}: informe um número inteiro.")
        number = int(parsed)
    if number < 0:
        raise CellError(f"{label}: não pode ser negativo.")
    return number


def money(value: object, label: str) -> Decimal | None:
    if blank(value):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raw = str(value)
    else:
        raw = str(value).replace("R$", "").replace(" ", "").strip()
        if "," in raw and "." in raw:
            if raw.rfind(",") > raw.rfind("."):
                raw = raw.replace(".", "").replace(",", ".")
            else:
                raw = raw.replace(",", "")
        elif "," in raw:
            raw = raw.replace(",", ".")
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        raise CellError(f"{label}: valor inválido ({value}).") from None
    if amount < 0:
        raise CellError(f"{label}: não pode ser negativo.")
    return amount.quantize(Decimal("0.01"))


def day(value: object, label: str) -> date | None:
    if blank(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value).strip().split(" ")[0]
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    if re.fullmatch(r"\d{5}(\.0+)?", raw):
        return _EXCEL_EPOCH + timedelta(days=int(float(raw)))
    raise CellError(f"{label}: data inválida ({value}); use dd/mm/aaaa.")
