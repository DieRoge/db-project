"""CLI for the same authenticated endpoint as Swagger."""
import argparse
import getpass
import json
import os
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description="Импорт площадок через API")
    parser.add_argument("file", type=Path)
    parser.add_argument("--email", default="org1@demo.test")
    args = parser.parse_args()
    secret = os.getenv("DEMO_PASSWORD") or getpass.getpass("Пароль: ")
    url = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
    try:
        with args.file.open("rb") as stream:
            response = httpx.post(url + "/imports/venues",
                                  files={"file": (args.file.name, stream, "text/csv")},
                                  auth=(args.email, secret), timeout=30, trust_env=False)
        print(f"HTTP {response.status_code}", json.dumps(response.json(), ensure_ascii=False))
        return 0 if response.status_code == 201 else 1
    except (OSError, httpx.HTTPError, ValueError) as error:
        print(f"Ошибка импорта: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
