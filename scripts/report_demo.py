"""Optional live data for presenting reports. Uses only public HTTP routes."""
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import httpx


def run(api, password):
    org = ("org1@demo.test", password)
    buyer = ("buyer1@demo.test", password)
    key = uuid4().hex[:8]

    def post(path, body, who=org):
        r = api.post(path, json=body, auth=who)
        r.raise_for_status()
        return r.json()

    venue = post("/venues", {"venue_name": "Сцена " + key, "address": "Москва", "capacity": 5})
    event = post("/events", {"event_name": "Вечер музыки " + key, "venue_id": venue["venue_id"],
                              "start_time": (datetime.now(timezone.utc)+timedelta(days=30)).isoformat()})
    eid = event["event_id"]
    post(f"/events/{eid}/publish", {"tariffs": [
        {"tariff_name": "Зал", "ticket_price": 500, "ticket_quota": 5}]})
    r = api.get("/tariffs", auth=org, params={"event_id": eid})
    r.raise_for_status()
    tid = r.json()[0]["tariff_id"]
    for _ in range(2):
        oid = post("/orders", {"tariff_id": tid, "qty": 2}, buyer)["order_id"]
        paid = post(f"/orders/{oid}/pay", {"outcome": "SUCCESS"}, buyer)
        if paid["order_status"] != "PAID":
            raise RuntimeError("Проверьте оплату заказа")
    r = api.get("/reports/daily-sales", params={"event_id":eid}, auth=org)
    r.raise_for_status()
    if sum(Decimal(row["revenue"]) for row in r.json()) != 2000:
        raise RuntimeError("Проверьте дневной отчёт")
    print(f"Готово: event_id={eid}, tariff_id={tid}, второй order_id={oid}")
    print("4 из 5 мест, 80%, 2000 ₽. Обновите снимок, затем верните второй заказ под buyer1.")
    print("Ожидается 1000 ₽ в живом отчёте и 2000 ₽ в снимке до следующего REFRESH.")


if __name__ == "__main__":
    with httpx.Client(base_url=os.getenv("API_URL","http://127.0.0.1:8000"),
                      timeout=30, trust_env=False) as api:
        run(api,os.environ["DEMO_PASSWORD"])
