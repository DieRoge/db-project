"""CSV validation and one atomic batch insert for the whole file."""
import csv
import io
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel, ValidationError

from app.auth import DB, Owner
from app.schemas import Venue

router = APIRouter(prefix="/imports", tags=["Импорт"])
LIMIT = 2 * 1024 * 1024
MAX_ROWS = 5000
HEADER = ["venue_name", "address", "capacity"]


class Receipt(BaseModel):
    rows_read: int
    inserted: int
    venue_ids: list[int]


def reject(message, line=None, status=422):
    raise HTTPException(status, {"line": line, "message": message, "inserted": 0})


def parse_csv(raw: bytes) -> list[tuple[int, Venue]]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        reject("Сохраните файл в UTF-8")
    stream = io.StringIO(text, newline="")
    delimiter = ";" if ";" in stream.readline() else ","
    stream.seek(0)
    reader = csv.reader(stream, delimiter=delimiter, strict=True)
    records, seen = [], {}
    line = 1
    try:
        header = next(reader, [])
        if [v.strip() for v in header] != HEADER:
            reject("Ожидается заголовок venue_name,address,capacity", 1)
        while True:
            line = reader.line_num + 1
            fields = next(reader, None)
            if fields is None:
                break
            if not fields:
                continue
            if len(records) >= MAX_ROWS:
                reject(f"Максимум {MAX_ROWS} площадок", line, 413)
            if len(fields) != 3 or any("\x00" in v for v in fields):
                reject("Нужны три поля без нулевых символов", line)
            name, address, capacity = (s.strip() for s in fields)
            if not re.fullmatch(r"[0-9]{1,10}", capacity) or not 1 <= int(capacity) <= 2147483647:
                reject("Вместимость должна быть целым числом от 1 до 2147483647", line)
            try:
                venue = Venue(venue_name=name, address=address, capacity=int(capacity))
            except ValidationError:
                reject("Укажите название (1–100 символов) и адрес (1–255 символов)", line)
            key = (venue.venue_name, venue.address)
            if key in seen:
                reject(f"Площадка повторяет строку {seen[key]}", line, 409)
            seen[key] = line
            records.append((line, venue))
    except csv.Error:
        reject("Ошибка структуры CSV или кавычек", line)
    if not records:
        reject("В файле нет площадок")
    return records


@router.post("/venues", status_code=201, summary="Загрузить площадки из CSV",
             responses={409: {"description": "Повтор площадки, пакет отменён"},
                        413: {"description": "Превышен размер файла или число записей"}})
def import_venues(file: UploadFile, db: DB, owner: Owner) -> Receipt:
    """UTF-8, до 2 МиБ и 5000 записей. Заголовок venue_name,address,capacity.
    Разделитель — запятая или точка с запятой. При ошибке весь пакет отменяется."""
    if Path(file.filename or "").suffix.lower() != ".csv":
        reject("Выберите файл .csv")
    raw = file.file.read(LIMIT + 1)
    if len(raw) > LIMIT:
        reject("Размер файла превышает 2 МиБ", status=413)
    records = parse_csv(raw)
    # ON CONFLICT handles concurrent imports. Any missing key aborts this savepoint,
    # including rows successfully inserted by the same SQL statement.
    with db.transaction():
        result = db.execute("""
            INSERT INTO public.venues(venue_name, address, capacity)
            SELECT * FROM unnest(%s::text[], %s::text[], %s::integer[])
            ON CONFLICT (venue_name, address) DO NOTHING
            RETURNING venue_id, venue_name, address
        """, ([v.venue_name for _, v in records], [v.address for _, v in records],
              [v.capacity for _, v in records])).fetchall()
        lookup = {(r["venue_name"], r["address"]): r["venue_id"] for r in result}
        ids = []
        for line, v in records:
            key = (v.venue_name, v.address)
            if key not in lookup:
                reject("Площадка с таким названием и адресом уже существует", line, 409)
            ids.append(lookup[key])
    return Receipt(rows_read=len(records), inserted=len(ids), venue_ids=ids)
