"""Measure the same workload before and after migration 05 in a disposable DB."""
import argparse
import json
from pathlib import Path

import psycopg

from app.config import settings
from app.database import connect
from app.migrations import install


def measure(db, query):
    runs = []
    for _ in range(6):
        with db.transaction(force_rollback=True):
            result = db.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query).fetchone()[0][0]
            runs.append(result)
    return sorted(runs[1:], key=lambda x: x["Execution Time"])[2]


def compare(db, output):
    install(db, indexes=False)
    db.autocommit = True
    db.execute(Path("db/seed/perf.sql").read_text(encoding="utf-8-sig"))
    queries = {f"Q{i}": Path(f"db/queries/q{i}.sql").read_text(encoding="utf-8-sig")
               for i in range(1, 5)}
    queries.update(
        Q5="SELECT * FROM report_availability(1)",
        Q6="SELECT * FROM report_occupancy(1,80)",
        Q7="SELECT * FROM report_daily_sales(1,current_date-6,current_date)",
        Q8="SELECT * FROM report_event_ranking(1)",
        INSERT="""INSERT INTO orders(customer_id,order_total,created_at,expires_at)
                  SELECT 1,500,now(),now()+interval '15 minutes' FROM generate_series(1,1000)"""
    )
    with db.transaction(force_rollback=True):
        before = {key: measure(db, query) for key, query in queries.items()}
        db.execute(Path("db/migration/05_indexes.sql").read_text(encoding="utf-8-sig"))
        after = {key: measure(db, query) for key, query in queries.items()}
    print("Query | Rows returned | Before (ms) | After (ms) | Shared hits before / after")
    for key in queries:
        a, b = before[key], after[key]
        rows = a["Plan"]["Actual Rows"]
        if rows != b["Plan"]["Actual Rows"]:
            raise RuntimeError(f"Row count changed for {key}")
        print(key, rows, a["Execution Time"], b["Execution Time"],
              a["Plan"]["Shared Hit Blocks"], b["Plan"]["Shared Hit Blocks"], sep=" | ")
        if output:
            output.mkdir(exist_ok=True, parents=True)
            data = dict(query=queries[key], before=a, after=b)
            (output / f"{key}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                               encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cfg = settings()
    with connect() as server:
        server.autocommit = True
        server.execute("CREATE DATABASE mura_perf")
        try:
            with psycopg.connect(host=cfg.db_host, port=cfg.db_port, dbname="mura_perf",
                                 user=cfg.db_user, password=cfg.db_password.get_secret_value()) as db:
                compare(db, args.output)
        finally:
            server.execute("DROP DATABASE mura_perf")


if __name__ == "__main__":
    main()
