from typing import Annotated

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from psycopg.rows import dict_row
from pydantic import BaseModel

from app.database import connect

router = APIRouter(tags=["Профиль"])
basic = HTTPBasic()
hasher = PasswordHasher()
dummy = hasher.hash("unused")


class Profile(BaseModel):
    user_id: int
    email: str
    customer_id: int | None
    organizer_id: int | None


def session():
    with connect() as db:
        db.row_factory = dict_row
        yield db


DB = Annotated[psycopg.Connection, Depends(session)]


def authenticate(db: DB, credentials: Annotated[HTTPBasicCredentials, Depends(basic)]):
    row = db.execute("""
        SELECT u.user_id, u.email, u.password_hash, c.customer_id, o.organizer_id
        FROM users u LEFT JOIN customers c USING(user_id)
        LEFT JOIN organizers o USING(user_id) WHERE u.email = %s
    """, (credentials.username,)).fetchone()
    try:
        valid = hasher.verify(row["password_hash"] if row else dummy, credentials.password)
    except (InvalidHashError, VerificationError):
        valid = False
    if not valid or not row:
        raise HTTPException(401, "Неверная почта или пароль",
                            headers={"WWW-Authenticate": "Basic"})
    return Profile(**row)


User = Annotated[Profile, Depends(authenticate)]


def organizer(user: User) -> int:
    if user.organizer_id is None:
        raise HTTPException(403, "Требуется профиль организатора")
    return user.organizer_id


Owner = Annotated[int, Depends(organizer)]


@router.get("/me", summary="Мой профиль")
def me(user: User) -> Profile:
    return user
