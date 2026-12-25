"""One-off local initialization as owner. Never imported by the HTTP server."""
import os
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from app.database import connect

TABLES = "users customers organizers venues events tags event_tags tariffs orders tickets".split()


def setup():
    password = os.environ.get("DEMO_PASSWORD")
    if not password:
        raise SystemExit("Set DEMO_PASSWORD in .env or run scripts/start.ps1")
    hasher = PasswordHasher()
    with connect() as db:
        existing = db.execute("""SELECT table_name FROM information_schema.tables
          WHERE table_schema='public' AND table_name=ANY(%s)""", (TABLES,)).fetchall()
        if existing and len(existing) != len(TABLES):
            raise SystemExit("Incomplete schema. No changes made. Check migrations.")
        if not existing:
            ddl = Path("db/migration/01_schema.sql").read_text(encoding="utf-8-sig")
            # The supplied DDL has its own BEGIN/COMMIT.
            db.commit()
            db.autocommit = True
            db.execute(ddl)
            db.autocommit = False
        db.execute("SELECT unit_price FROM tickets LIMIT 0")
        if db.execute("SELECT to_regprocedure('public.api_publish_event_v1(integer,integer)')").fetchone()[0] is None:
            db.execute(Path("db/migration/api_publish_v1.sql").read_text(encoding="utf-8-sig"))
        for i in (1, 2):
            for role in ("org", "buyer"):
                email = f"{role}{i}@demo.test"
                row = db.execute("SELECT user_id,password_hash FROM users WHERE email=%s",
                                 (email,)).fetchone()
                if row:
                    try:
                        hasher.verify(row[1], password)
                    except (VerificationError, ValueError):
                        raise SystemExit(f"Existing account {email} uses another password. "
                                         "Restore original DEMO_PASSWORD. No reset performed.")
                    relation = "organizers" if role == "org" else "customers"
                    if not db.execute(f"SELECT 1 FROM {relation} WHERE user_id=%s", (row[0],)).fetchone():
                        raise SystemExit(f"Check existing profile for {email}")
                    continue
                uid = db.execute("""INSERT INTO users(email,password_hash)
                        VALUES (%s,%s) RETURNING user_id""", (email, hasher.hash(password))).fetchone()[0]
                if role == "org":
                    db.execute("""INSERT INTO organizers(user_id,company_name,inn)
                               VALUES (%s,%s,%s)""", (uid, f"Организатор {i}", f"990077000{i}"))
                else:
                    db.execute("""INSERT INTO customers(user_id,customer_name,phone,birth_date)
                               VALUES (%s,%s,%s,'2000-01-01')""",
                               (uid, f"Покупатель {i}", f"+7000111220{i}"))
    print("Schema and 4 local demo profiles ready.")


if __name__ == "__main__":
    setup()
