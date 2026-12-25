from pathlib import Path
from uuid import uuid4

import pytest

from test_catalog import client, buyer, org, pytestmark

header = "venue_name,address,capacity\n"


def send(c, raw, user=org, name="venues.csv"):
    return c.post("/imports/venues", files={"file": (name, raw, "text/csv")}, auth=user)


def test_examples(client):
    def sample(kind):
        return send(client, Path(f"samples/venues_{kind}.csv").read_bytes())

    bad = sample("invalid")
    assert bad.status_code == 422 and bad.json()["detail"]["line"] == 3
    ok = sample("valid")
    assert ok.status_code == 201 and ok.json()["inserted"] == 3
    first = ok.json()["venue_ids"][0]
    assert client.get(f"/venues/{first}").json()["venue_name"] == "Сцена на Неве"
    assert sample("valid").status_code == 409
    conflict = sample("conflict")
    assert conflict.status_code == 409 and conflict.json()["detail"]["line"] == 3
    # Inserting both probe rows again can only succeed if neither survived the failures.
    check = send(client, header+"Проверка отката,Москва,50\nПроверка валидации,Москва,500")
    assert check.status_code == 201


def test_bom_semicolon(client):
    raw = ('\ufeffvenue_name;address;capacity\r\n"Зал; ' + uuid4().hex + '";Москва;12\r\n').encode()
    assert send(client, raw).status_code == 201


def test_roles(client):
    raw = header+"А,Б,1"
    assert send(client, raw, None).status_code == 401
    assert send(client, raw, buyer).status_code == 403


@pytest.mark.parametrize("raw,code", [
    ("name,address,capacity\nA,B,3",422), (header,422), (b"\xff",422),
    (header+"A,B,1\nA,B,2",409), (header+"   ,B,1",422),
    (header+"A,B,2147483648",422), (header+"A,B,1.5",422),
    (header+"A,B,0",422), (header+'A,"B,1',422), (header+"A,B",422),
    (header+"A,B,1,2",422), (b"x"*(2*1024*1024+1),413),
    (header+"".join(f"X{i},Y,1\n" for i in range(5001)),413)
])
def test_bad_files(client, raw, code):
    response = send(client, raw)
    assert response.status_code == code
    assert response.json()["detail"]["inserted"] == 0
