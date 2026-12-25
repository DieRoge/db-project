"""Install the schema, booking logic, reports and optional performance indexes."""
from pathlib import Path

ROOT = Path("db/migration")
TABLES = "users customers organizers venues events tags event_tags tariffs orders tickets".split()
TRIGGERS = {
    "venues": ["check_venue_capacity"], "events": ["check_event"],
    "tariffs": ["check_tariffs"], "orders": ["check_order_status", "audit_orders"],
    "tickets": ["check_ticket_status", "audit_tickets"],
}
FUNCTIONS = [
    "reserve_order(integer,integer,integer)", "settle_order(integer,text)",
    "refund_order(integer,integer)", "expire_orders()", "change_booking(integer,text,integer)",
]


def install(db, *, indexes=True):
    # Files 01 to 04 includes BEGIN and COMMIT. Never wrap them in an outer transaction.
    db.autocommit = True

    def scalar(statement, *args):
        return db.execute(statement, args).fetchone()[0]

    def step(name, checks):
        if all(checks):
            return
        if any(checks):
            raise RuntimeError(f"Partial migration: {name}. Check the schema before retrying.")
        print("Applying", name)
        db.execute((ROOT / name).read_text(encoding="utf-8-sig"))

    db.execute("SELECT pg_advisory_lock(730056)")
    try:
        step("01_schema.sql", [scalar("SELECT to_regclass(%s)", "public."+t) for t in TABLES])
        db.execute("SELECT unit_price FROM public.tickets LIMIT 0")
        step("02_expiry.sql", [
            scalar("SELECT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public' "
                   "AND table_name='orders' AND column_name='expires_at' AND is_nullable='NO')"),
            scalar("SELECT EXISTS(SELECT FROM pg_constraint WHERE conrelid='public.orders'::regclass "
                   "AND conname='chk_orders_expiry')")])
        step("03_rules.sql", [scalar("SELECT to_regclass('public.audit_log')")] + [
            scalar("SELECT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=%s::regclass AND tgname=%s)",
                   "public."+table, trigger) for table, names in TRIGGERS.items() for trigger in names])
        step("04_booking.sql", [scalar("SELECT to_regprocedure(%s)", "public."+f) for f in FUNCTIONS])
        if not scalar("SELECT to_regprocedure('public.api_publish_event_v1(integer,integer)')"):
            with db.transaction():
                db.execute((ROOT / "api_publish_v1.sql").read_text(encoding="utf-8-sig"))
        # Apply the views and the four SQL functions together. Leave the snapshot
        # unchanged on restart so that refresh remains an explicit operation.
        with db.transaction():
            for name in ("views/analytics", "queries/05_availability", "queries/06_occupancy",
                         "queries/07_daily_sales", "queries/08_event_ranking"):
                db.execute((Path("db") / (name + ".sql")).read_text(encoding="utf-8-sig"))
        if indexes:
            with db.transaction():
                db.execute((ROOT / "05_indexes.sql").read_text(encoding="utf-8-sig"))
    finally:
        db.rollback()
        db.execute("SELECT pg_advisory_unlock(730056)")
        db.autocommit = False
