"""Run tests in a fresh database. Only the disposable database created here is dropped."""
import os
import subprocess
import sys
from uuid import uuid4

from psycopg import sql

from app.database import connect


def main():
    name = "test_" + uuid4().hex
    target = sql.Identifier(name)
    owner = dict(os.environ, DB_NAME=name)
    app_env = dict(owner, DB_USER="parter_app", DB_PASSWORD=os.environ["TEST_APP_PASSWORD"],
                   TEST_OWNER_PASSWORD=os.environ["DB_PASSWORD"], TEST_DB_NAME=name)
    if not owner.get("DEMO_PASSWORD"):
        raise SystemExit("Set DEMO_PASSWORD before testing")
    with connect() as db:
        db.autocommit = True
        db.execute(sql.SQL("CREATE DATABASE {}").format(target))
        try:
            subprocess.run([sys.executable, "-m", "app.setup_demo"], env=owner, check=True)
            return subprocess.call([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                                   env=app_env)
        finally:
            db.execute(sql.SQL("DROP DATABASE {}").format(target))


if __name__ == "__main__":
    sys.exit(main())
