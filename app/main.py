from typing import Literal

import psycopg
from fastapi import HTTPException
from fastapi_offline import FastAPIOffline
from pydantic import BaseModel

from app import database

app = FastAPIOffline(
    title="Партер",
    description="Сервис подбора и бронирования билетов на мероприятия.",
    version="0.1.0",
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
