from fastapi.responses import JSONResponse
from app import auth, catalog, publication, orders, venue_import, reports
from typing import Literal

import psycopg
from fastapi import HTTPException
from fastapi_offline import FastAPIOffline
from pydantic import BaseModel

from app import database

app = FastAPIOffline(
    title="Билетный сервис",
    description="Сервис подбора и бронирования билетов на мероприятия.",
    version="0.9.0",
)


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    database: Literal["connected"] = "connected"


@app.get("/health", tags=["Система"], summary="Проверить подключение к PostgreSQL",
         responses={503: {"description": "База данных недоступна"}})
def health() -> Health:
    """Выполняет SELECT 1 через роль приложения."""
    try:
        if database.ping():
            return Health()
    except psycopg.Error:
        pass
    raise HTTPException(status_code=503, detail="База данных недоступна")


@app.exception_handler(psycopg.Error)
async def pg_error(request, exc):
    errors = {
        "23505": (409, "Запись уже существует"),
        "23503": (409, "Проверьте связанные записи и идентификаторы"),
        "23514": (422, "Нарушено ограничение данных"),
        "22003": (422, "Число вне допустимого диапазона"),
        "PT422": (422, "Нарушено бизнес-правило"),
        "PT409": (409, "Конфликт данных"),
        "PT403": (403, "Недостаточно прав"),
        "PT404": (404, "Запись не найдена"),
    }
    default = (503, "База данных недоступна") if isinstance(exc, psycopg.OperationalError) else (
        500, "Ошибка базы данных")
    status, detail = errors.get(exc.sqlstate, default)
    return JSONResponse(status_code=status, content={"detail": detail})


app.include_router(auth.router)
app.include_router(catalog.router)
app.include_router(publication.router)
app.include_router(orders.router)
app.include_router(venue_import.router)
app.include_router(reports.router)
