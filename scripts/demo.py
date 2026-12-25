"""Repeatable local acceptance demo through HTTP. Leaves its records for inspection."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import httpx


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(api, password):
    org, first, second = "org1", "buyer1", "buyer2"
    suffix = uuid4().hex[:10]

    def request(user, method, path, expected=200, **kwargs):
        result = api.request(method, path, auth=(user + "@demo.test", password), **kwargs)
        check(result.status_code == expected,
              f"{method} {path}: ожидался HTTP {expected}, получен {result.status_code}")
        return result.json()

    def upload(rows, expected):
        content = ("venue_name,address,capacity\n" + rows).encode()
        return request(org, "POST", "/imports/venues", expected,
                       files={"file": ("demo.csv", content, "text/csv")})

    print(f"Демонстрация {suffix}", flush=True)
    row = f"Зал {suffix},Москва,2\n"
    probe = f"Проба {suffix},Казань,10\n"
    bad = upload(probe + "Ошибка,Сочи,-1\n", 422)
    check(bad["detail"]["line"] == 3, "Не обнаружена ошибка строки 3")
    venues = upload(row + probe, 201)["venue_ids"]
    conflict = upload(f"Откат {suffix},Омск,10\n" + row, 409)
    check(conflict["detail"]["line"] == 3, "Ожидался конфликт с залом")
    print(f"1. Импорт: 422, затем 201 (ID {venues}), конфликт 409")
    name = "Концерт " + suffix
    tag = request(org, "POST", "/tags", 201, json={"tag_name": "Джаз " + suffix})
    event = request(org, "POST", "/events", 201, json={
        "event_name": name, "venue_id": venues[0],
        "start_time": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()})
    eid = event["event_id"]
    path = f"/events/{eid}"
    tariff = {"tariff_name": "Стандарт", "ticket_price": 500, "ticket_quota": 2}
    body = {"tag_ids": [tag["tag_id"]], "tariffs": [dict(tariff, ticket_quota=3)]}
    request(org, "POST", path + "/publish", 422, json=body)
    draft = request(org, "GET", path)
    check(draft["status"] == "DRAFT" and not draft["tags"], "Не откатилась публикация")
    request(org, "POST", path + "/publish", json=dict(body, tariffs=[tariff]))
    found = request(first, "GET", "/events", params={"scope":"public", "tag":tag["tag_name"]})
    check([x["event_id"] for x in found] == [eid], "Событие отсутствует в афише")
    tid = request(first, "GET", "/tariffs", params={"event_id":eid})[0]["tariff_id"]
    print(f"2. Публикация: 422 → DRAFT → PUBLISHED. event_id={eid}, tariff_id={tid}")

    def verify(sold):
        actual = request(first, "GET", f"/tariffs/{tid}")
        status = request(first, "GET", path)["status"]
        check(actual["sold_count"] == sold and status == ("SOLD_OUT" if sold == 2 else "PUBLISHED"),
              "Не совпали счётчик мест и статус события")

    data = {"tariff_id": tid, "qty": 2}
    order = request(first, "POST", "/orders", 201, json=data)
    oid = order["order_id"]
    url = f"/orders/{oid}"
    check(Decimal(order["order_total"]) == 1000 and order["order_status"] == "PENDING", "Ошибка суммы")
    verify(2)
    request(second, "GET", url, 403)
    request(second, "POST", "/orders", 409, json=data)
    paid = request(first, "POST", url+"/pay", json={"outcome":"SUCCESS"})
    tickets = request(first, "GET", url+"/tickets")
    check(paid["order_status"] == "PAID" and len({t["code"] for t in tickets
          if t["code"] and t["status"] == "ACTIVE"}) == 2, "Ошибка выдачи билетов")
    verify(2)
    print(f"3. order_id={oid}: 1 000 ₽, два ACTIVE, чужой заказ 403, нет мест 409")
    refunded = request(first, "POST", url+"/refund")
    check(refunded["order_status"] == "REFUNDED", "Не выполнен возврат")
    request(first, "POST", url+"/refund", 409)
    verify(0)
    print("4. Возврат: REFUNDED, снова 2 места. Повторный возврат 409")

    single = dict(data, qty=1)
    held = request(first, "POST", "/orders", 201, json=single)
    barrier = Barrier(2)

    def compete(user):
        barrier.wait(timeout=10)
        return user, api.post("/orders", json=single, auth=(user + "@demo.test", password))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compete, [first, second]))
    check(sorted(r.status_code for _, r in results) == [201,409], "Ошибка конкурентного резервирования")
    verify(2)
    winner, success = next((u, r) for u, r in results if r.status_code == 201)
    print(f"5. Последнее место: {winner} получил 201, второй покупатель 409")
    for user, item in [(first, held), (winner, success.json())]:
        cancelled = request(user, "POST", f"/orders/{item['order_id']}/pay", json={"outcome":"FAILED"})
        check(cancelled["order_status"] == "CANCELLED", "Ошибка отмены")
    verify(0)
    print(f"Готово. Осталось 2 места. Для проверки аудита: order_id={oid}. Поиск по q={suffix}")


if __name__ == "__main__":
    secret = os.getenv("DEMO_PASSWORD")
    if not secret:
        raise SystemExit("Нет DEMO_PASSWORD. Запустите scripts/start.ps1")
    try:
        with httpx.Client(base_url=os.getenv("API_URL", "http://127.0.0.1:8000"),
                          timeout=30, trust_env=False) as client:
            run(client, secret)
    except (httpx.HTTPError, RuntimeError) as error:
        raise SystemExit(f"Проверка остановлена: {error}")
