"""v1.1: platillos agotados y porciones del día, promociones por horario, lista de espera y asistencia."""
from datetime import datetime, timedelta

from test_api import make_user
from test_r2_salon import add, open_tab, rest  # noqa: F401  (fixture)

from app import carta
from app.main import now_local


# ───────────────────────── agotados y porciones ─────────────────────────
def test_agotado_no_se_pide(client, auth, login, rest):
    cocina = make_user(client, auth, login, "Cocina", "Chef")
    mesero = make_user(client, auth, login, "Mesero", "Mario")
    pid = rest["burger"]["id"]
    assert client.put(f"/api/products/{pid}/availability", json={"sold_out": True}, headers=mesero).status_code == 403
    r = client.put(f"/api/products/{pid}/availability", json={"sold_out": True}, headers=cocina)
    assert r.status_code == 200 and r.json()["sold_out"] is True
    t = open_tab(client, mesero, rest)
    r = client.post(f"/api/tabs/{t['id']}/lines", json={"product_id": pid}, headers=mesero)
    assert r.status_code == 400 and "agotado" in r.json()["detail"]
    menu = {m["id"]: m for m in client.get("/api/menu/availability", headers=mesero).json()}
    assert menu[pid]["sold_out"] is True and menu[rest["cola"]["id"]]["sold_out"] is False
    assert client.post("/api/menu/availability/reset", headers=cocina).json()["count"] == 1
    assert client.post(f"/api/tabs/{t['id']}/lines", json={"product_id": pid}, headers=mesero).status_code == 200


def test_porciones_se_descuentan_al_enviar(client, auth, rest):
    pid = rest["burger"]["id"]
    assert client.put(f"/api/products/{pid}/availability", json={"portions_left": 3}, headers=auth).status_code == 200
    a, b = open_tab(client, auth, rest, "1"), open_tab(client, auth, rest, "2")
    assert client.post(f"/api/tabs/{a['id']}/lines", json={"product_id": pid, "qty": 4}, headers=auth).status_code == 400  # solo quedan 3
    add(client, auth, a, rest["burger"], 2)
    add(client, auth, b, rest["burger"], 2)  # al pedir todavía alcanza; al enviar se reparten
    assert client.post(f"/api/tabs/{a['id']}/send", headers=auth).status_code == 200
    r = client.post(f"/api/tabs/{b['id']}/send", headers=auth)
    assert r.status_code == 400 and "solo quedan 1" in r.json()["detail"]
    assert client.get(f"/api/tabs/{b['id']}", headers=auth).json()["pending"] == 1  # no se envió nada
    menu = {m["id"]: m for m in client.get("/api/menu/availability?only_limited=true", headers=auth).json()}
    assert menu[pid]["portions_left"] == 1 and menu[pid]["sold_out"] is False
    lid = next(ln["id"] for ln in client.get(f"/api/tabs/{b['id']}", headers=auth).json()["lines"] if ln["status"] == "nueva")
    assert client.put(f"/api/tabs/{b['id']}/lines/{lid}", json={"qty": 1}, headers=auth).status_code == 200
    assert client.post(f"/api/tabs/{b['id']}/send", headers=auth).status_code == 200
    menu = {m["id"]: m for m in client.get("/api/menu/availability", headers=auth).json()}
    assert menu[pid]["portions_left"] == 0 and menu[pid]["sold_out"] is True  # se acabaron: agotado solo
    assert client.post(f"/api/tabs/{a['id']}/lines", json={"product_id": pid}, headers=auth).status_code == 400


def test_insumo_no_tiene_disponibilidad(client, auth, rest):
    assert client.put(f"/api/products/{rest['carne']['id'] if isinstance(rest['carne'], dict) else rest['carne']}/availability",
                      json={"sold_out": True}, headers=auth).status_code == 400


# ───────────────────────── promociones por horario ─────────────────────────
def _promo(client, auth, rest, **extra):
    now = now_local()
    body = {"name": "Happy hour", "percent": 20, "product_id": rest["cola"]["id"], "days": "1234567",
            "start_time": (now - timedelta(hours=1)).strftime("%H:%M"), "end_time": (now + timedelta(hours=1)).strftime("%H:%M"), **extra}
    return client.post("/api/promotions", json=body, headers=auth)


def test_promocion_rebaja_el_precio_al_pedir(client, auth, login, rest):
    if not (1 <= now_local().hour <= 22):
        return  # cerca de medianoche la ventana de ±1 h cruza el día; ese caso se prueba aparte
    mesero = make_user(client, auth, login, "Mesero", "Mario")
    assert _promo(client, mesero, rest).status_code == 403  # se necesita el permiso de precios
    r = _promo(client, auth, rest)
    assert r.status_code == 200 and r.json()["running"] is True
    t = open_tab(client, mesero, rest)
    tab = add(client, mesero, t, rest["cola"], 2)
    ln = tab["lines"][-1]
    assert ln["unit_price"] == 24 and "Happy hour -20%" in ln["description"] and tab["total"] == 48
    tab = add(client, mesero, t, rest["burger"], 1)  # la hamburguesa no está en promoción
    assert tab["lines"][-1]["unit_price"] == 100
    pr = r.json()
    body = {**{k: pr[k] for k in ("name", "percent", "product_id", "days", "start_time", "end_time")}, "active": False}
    assert client.put(f"/api/promotions/{pr['id']}", json=body, headers=auth).status_code == 200
    assert add(client, mesero, t, rest["cola"], 1)["lines"][-1]["unit_price"] == 30
    # se cobra con el precio rebajado
    total = client.get(f"/api/tabs/{t['id']}", headers=auth).json()["total"]
    assert total == 48 + 100 + 30
    assert client.post(f"/api/tabs/{t['id']}/send", headers=auth).status_code == 200
    r = client.post(f"/api/tabs/{t['id']}/pay", json={"payments": [{"method": "Efectivo", "amount": total}]}, headers=auth)
    assert r.status_code == 200, r.text
    # la factura dice la promoción en la línea rebajada, y solo en esa
    doc_id = client.get(f"/api/tabs/{t['id']}", headers=auth).json()["settlements"][0]["document_id"]
    items = client.get(f"/api/documents/{doc_id}", headers=auth).json()["document"]["items"]
    promo_lines = [i for i in items if "Happy hour -20%" in i["description"]]
    assert len(promo_lines) == 1 and promo_lines[0]["price"] == 24 and promo_lines[0]["qty"] == 2
    assert all("Happy hour" not in i["description"] for i in items if i["price"] in (100, 30))
    # el PDF de la factura (fuente latin-1) y la comanda impresa (cp858) no pierden ningún signo de la promoción
    from app import cocina, pdf
    assert pdf.t("Refresco · Happy hour −20%") == "Refresco · Happy hour -20%"
    assert b"?" not in cocina._text("Refresco · Happy hour −20% “sin hielo”")


def test_validaciones_de_promocion(client, auth, rest):
    assert _promo(client, auth, rest, department_id=rest["dep"]).status_code == 400  # platillo y departamento a la vez
    assert _promo(client, auth, rest, product_id=None).status_code == 400  # ninguno
    assert _promo(client, auth, rest, days="89").status_code == 400
    assert _promo(client, auth, rest, start_time="25:00").status_code == 400
    assert _promo(client, auth, rest, percent=0).status_code == 422
    assert _promo(client, auth, rest, date_from="2026-12-10", date_to="2026-12-01").status_code == 400


def test_horario_que_cruza_la_medianoche():
    pr = carta.Promotion(name="Trasnoche", percent=10, days="5", start_time="22:00", end_time="02:00", active=1)  # viernes en la noche
    friday = datetime(2026, 12, 18, 23, 30)  # viernes
    assert friday.isoweekday() == 5
    assert carta._applies_at(pr, friday)
    assert carta._applies_at(pr, datetime(2026, 12, 19, 1, 30))  # sábado de madrugada: sigue siendo la noche del viernes
    assert not carta._applies_at(pr, datetime(2026, 12, 19, 23, 0))  # sábado en la noche, no
    assert not carta._applies_at(pr, datetime(2026, 12, 18, 21, 0))
    pr.active = 0
    assert not carta._applies_at(pr, friday)


def test_gana_la_mayor_rebaja(client, auth, rest):
    if not (1 <= now_local().hour <= 22):
        return
    assert _promo(client, auth, rest, name="Bebidas", percent=10, product_id=None, department_id=rest["dep"]).status_code == 200
    assert _promo(client, auth, rest, name="Refresco", percent=25).status_code == 200
    t = open_tab(client, auth, rest)
    ln = add(client, auth, t, rest["cola"], 1)["lines"][-1]
    assert ln["unit_price"] == 22.5 and "Refresco" in ln["description"]
    ln = add(client, auth, t, rest["burger"], 1)["lines"][-1]  # mismo departamento: −10 %
    assert ln["unit_price"] == 90


# ───────────────────────── lista de espera ─────────────────────────
def test_lista_de_espera(client, auth, rest):
    a = client.post("/api/waitlist", json={"name": "Carlos", "guests": 3, "quoted_minutes": 20}, headers=auth).json()
    b = client.post("/api/waitlist", json={"name": "Sofía", "guests": 2, "phone": "9555-1234"}, headers=auth).json()
    assert a["position"] == 1 and b["position"] == 2
    assert client.post("/api/waitlist", json={"name": " "}, headers=auth).status_code == 400
    assert client.post(f"/api/waitlist/{a['id']}/seat", json={}, headers=auth).status_code == 400  # sin mesa
    busy = open_tab(client, auth, rest, "1")
    assert client.post(f"/api/waitlist/{a['id']}/seat", json={"table_ids": [rest["mesas"]["1"]]}, headers=auth).status_code == 400  # ocupada
    r = client.post(f"/api/waitlist/{a['id']}/seat", json={"table_ids": [rest["mesas"]["3"]]}, headers=auth)
    assert r.status_code == 200 and r.json()["tab"]["name"] == "Carlos" and r.json()["tab"]["guests"] == 3 and r.json()["entry"]["status"] == "Sentado"
    assert client.post(f"/api/waitlist/{a['id']}/status", json={"status": "Se fue"}, headers=auth).status_code == 400  # ya sentado
    assert client.post(f"/api/waitlist/{b['id']}/status", json={"status": "Sentado"}, headers=auth).status_code == 400
    assert client.post(f"/api/waitlist/{b['id']}/status", json={"status": "Se fue"}, headers=auth).status_code == 200
    wl = client.get("/api/waitlist", headers=auth).json()
    assert wl["waiting"] == [] and {x["name"] for x in wl["done"]} == {"Carlos", "Sofía"} and wl["average_wait_minutes"] == 0
    assert busy["id"] != r.json()["tab"]["id"]


# ───────────────────────── asistencia ─────────────────────────
def test_entrada_y_salida(client, auth, login):
    mesero = make_user(client, auth, login, "Mesero", "Mario")
    assert client.get("/api/attendance/me", headers=mesero).json()["open"] is None
    assert client.post("/api/attendance/clock", json={"action": "salida"}, headers=mesero).status_code == 400  # sin entrada
    r = client.post("/api/attendance/clock", json={"action": "entrada"}, headers=mesero)
    assert r.status_code == 200 and r.json()["open"] is True
    assert client.post("/api/attendance/clock", json={"action": "entrada"}, headers=mesero).status_code == 400  # doble toque
    assert client.post("/api/attendance/clock", json={"action": "pausa"}, headers=mesero).status_code == 422
    r = client.post("/api/attendance/clock", json={"action": "salida", "note": "cierre"}, headers=mesero)
    assert r.status_code == 200 and r.json()["open"] is False and r.json()["note"] == "cierre"
    assert client.get("/api/attendance", headers=mesero).status_code == 403  # el reporte es de la gerencia
    rep = client.get("/api/attendance", headers=auth).json()
    assert [p["user_name"] for p in rep["people"]] == ["Mario"] and rep["people"][0]["days"] == 1


def test_cerrar_jornada_olvidada(client, auth, login):
    mesero = make_user(client, auth, login, "Mesero", "Mario")
    row = client.post("/api/attendance/clock", json={"action": "entrada"}, headers=mesero).json()
    from app.asistencia import TimeClock
    from app.main import SessionLocal
    db = SessionLocal()
    try:
        db.get(TimeClock, row["id"]).clock_in = now_local() - timedelta(hours=20)
        db.commit()
    finally:
        db.close()
    rep = client.get("/api/attendance", headers=auth).json()
    assert rep["rows"][0]["check"] is True and rep["people"][0]["check"] == 1
    out = (now_local() - timedelta(hours=12)).replace(microsecond=0).isoformat()
    assert client.post(f"/api/attendance/{row['id']}/close", json={"clock_out": out, "note": "olvidó"}, headers=mesero).status_code == 403
    future = (now_local() + timedelta(hours=1)).replace(microsecond=0).isoformat()
    assert client.post(f"/api/attendance/{row['id']}/close", json={"clock_out": future, "note": "olvidó"}, headers=auth).status_code == 400
    r = client.post(f"/api/attendance/{row['id']}/close", json={"clock_out": out, "note": "olvidó marcar"}, headers=auth)
    assert r.status_code == 200 and 7.9 <= r.json()["hours"] <= 8 and r.json()["fixed_by"]
    assert client.post(f"/api/attendance/{row['id']}/close", json={"clock_out": out, "note": "otra vez"}, headers=auth).status_code == 400
