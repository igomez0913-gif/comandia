"""v1.1: pedidos para llevar y a domicilio (entrega, comanda y tablero) y reservas (choques de horario, sentar y plano)."""
from datetime import timedelta

from test_api import make_user
from test_r2_salon import add, open_tab, rest  # noqa: F401  (fixture)

from app.main import now_local


def _iso(dt):
    return dt.replace(microsecond=0).isoformat()


# ───────────────────────── para llevar y domicilio ─────────────────────────
def test_domicilio_pide_direccion_y_no_ocupa_mesas(client, auth, rest):
    r = client.post("/api/tabs", json={"kind": "domicilio", "name": "Ana", "phone": "9999-0000"}, headers=auth)
    assert r.status_code == 400 and "dirección" in r.json()["detail"]
    r = client.post("/api/tabs", json={"kind": "llevar", "table_ids": [rest["mesas"]["1"]], "name": "Ana"}, headers=auth)
    assert r.status_code == 400
    assert client.post("/api/tabs", json={"kind": "llevar"}, headers=auth).status_code == 400  # sin nombre ni teléfono
    assert client.post("/api/tabs", json={"kind": "avion", "name": "x"}, headers=auth).status_code == 400


def test_pedido_a_domicilio_de_principio_a_fin(client, auth, rest):
    promised = now_local() + timedelta(minutes=45)
    t = client.post("/api/tabs", json={"kind": "domicilio", "name": "Ana", "phone": "9999-0000", "address": "Col. Palmira, casa 12",
                                        "promised_at": _iso(promised)}, headers=auth).json()
    assert t["kind"] == "domicilio" and t["delivery_status"] == "pendiente" and t["tables"] == [] and not t["late"]
    add(client, auth, t, rest["burger"], 2)
    assert client.post(f"/api/tabs/{t['id']}/send", headers=auth).status_code == 200

    # la cocina ve que es a domicilio y la comanda impresa lo dice en grande
    k = client.get("/api/kitchen", headers=auth).json()["comandas"]
    mine = [c for c in k if c["tab_id"] == t["id"]]
    assert mine and mine[0]["tab_kind"] == "domicilio" and mine[0]["promised_at"]
    from app import cocina
    from app.main import SessionLocal
    db = SessionLocal()
    try:
        raw = cocina.render_comanda(db.get(cocina.Comanda, mine[0]["id"])).decode("cp858")
    finally:
        db.close()
    assert "A DOMICILIO" in raw and "Col. Palmira" in raw and "9999-0000" in raw and "Para las" in raw

    board = client.get("/api/orders", headers=auth).json()
    assert [x["id"] for x in board["pending"]] == [t["id"]]

    put = lambda body: client.put(f"/api/tabs/{t['id']}/delivery", json=body, headers=auth)
    assert put({"status": "en_camino"}).status_code == 400  # sin repartidor no sale
    assert put({"status": "volando"}).status_code == 400
    assert put({"status": "listo"}).status_code == 200
    r = put({"status": "en_camino", "courier": "Moto 2"})
    assert r.status_code == 200 and r.json()["dispatched_at"] and r.json()["courier"] == "Moto 2"
    assert put({"status": "listo"}).status_code == 400  # no retrocede
    r = put({"status": "entregado"})
    assert r.status_code == 200 and r.json()["delivered_at"] and r.json()["status"] == "Abierta"  # pago contra entrega: sigue por cobrar
    assert put({"status": "pendiente"}).status_code == 400
    board = client.get("/api/orders", headers=auth).json()
    assert board["pending"] == [] and [x["id"] for x in board["delivered"]] == [t["id"]] and board["unpaid_delivered"] == 1

    total = client.get(f"/api/tabs/{t['id']}", headers=auth).json()["total"]
    r = client.post(f"/api/tabs/{t['id']}/pay", json={"payments": [{"method": "Efectivo", "amount": total}]}, headers=auth)
    assert r.status_code == 200, r.text
    assert client.get(f"/api/tabs/{t['id']}", headers=auth).json()["status"] == "Cerrada"
    log = [x["action"] for x in client.get("/api/audit", headers=auth).json()["rows"]]
    assert "Actualizó entrega" in log


def test_para_llevar_no_pasa_por_en_camino_y_se_puede_sentar(client, auth, rest):
    t = client.post("/api/tabs", json={"kind": "llevar", "name": "Luis"}, headers=auth).json()
    put = lambda body: client.put(f"/api/tabs/{t['id']}/delivery", json=body, headers=auth)
    assert put({"status": "en_camino", "courier": "x"}).status_code == 400
    assert client.get("/api/tabs?kind=llevar", headers=auth).json()[0]["id"] == t["id"]
    assert client.get("/api/tabs?kind=mesa", headers=auth).json() == []
    # el cliente decide comer aquí: la cuenta pasa al salón
    r = client.post(f"/api/tabs/{t['id']}/move", json={"table_ids": [rest["mesas"]["2"]]}, headers=auth)
    assert r.status_code == 200 and r.json()["kind"] == "mesa"
    assert put({"status": "listo"}).status_code == 400  # ya es del salón


def test_pedido_atrasado(client, auth, rest):
    t = client.post("/api/tabs", json={"kind": "llevar", "phone": "3333-1111", "promised_at": _iso(now_local() - timedelta(minutes=5))}, headers=auth).json()
    assert t["late"] is True
    assert client.put(f"/api/tabs/{t['id']}/delivery", json={"status": "entregado"}, headers=auth).json()["late"] is False


def test_cocina_ve_el_tablero_pero_no_cambia_entregas(client, auth, login, rest):
    cocina = make_user(client, auth, login, "Cocina", "Chef")
    t = client.post("/api/tabs", json={"kind": "llevar", "name": "Luis"}, headers=auth).json()
    assert client.get("/api/orders", headers=cocina).status_code == 200
    assert client.put(f"/api/tabs/{t['id']}/delivery", json={"status": "listo"}, headers=cocina).status_code == 403


# ───────────────────────── reservas ─────────────────────────
def _reserve(client, auth, rest, mesas=("1",), start=None, **extra):
    start = start or now_local() + timedelta(hours=2)
    body = {"name": "Familia Pérez", "phone": "9888-7777", "guests": 4, "starts_at": _iso(start), "table_ids": [rest["mesas"][m] for m in mesas], **extra}
    return client.post("/api/reservations", json=body, headers=auth)


def test_reserva_y_choque_de_horario(client, auth, rest):
    r = _reserve(client, auth, rest)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["number"].startswith("RS-") and res["status"] == "Pendiente" and res["tables"][0]["name"] == "1" and res["warnings"] == []
    base = now_local() + timedelta(hours=2)
    # la mesa 1 está apartada 2 horas: a la hora y media choca, a las 2 horas ya no
    r = _reserve(client, auth, rest, start=base + timedelta(minutes=90))
    assert r.status_code == 400 and "ya está reservada" in r.json()["detail"]
    assert _reserve(client, auth, rest, start=base + timedelta(minutes=120)).status_code == 200
    assert _reserve(client, auth, rest, mesas=("3",), start=base + timedelta(minutes=30)).status_code == 200  # otra mesa, sin problema
    # pocas sillas: se acepta con aviso
    r = _reserve(client, auth, rest, mesas=("2",), start=base, guests=5)
    assert r.status_code == 200 and "2 sillas" in r.json()["warnings"][0]
    day = base.date().isoformat()
    assert len(client.get(f"/api/reservations?day={day}", headers=auth).json()) >= 3 or base.date() != now_local().date()


def test_validaciones_de_reserva(client, auth, rest):
    assert _reserve(client, auth, rest, start=now_local() - timedelta(hours=2)).status_code == 400  # ya pasó
    assert _reserve(client, auth, rest, name=" ").status_code == 400
    salon_items = client.get("/api/salons", headers=auth).json()[0]["items"]
    planta = next(i["id"] for i in salon_items if i["kind"] == "planta")
    r = client.post("/api/reservations", json={"name": "X", "starts_at": _iso(now_local() + timedelta(hours=1)), "table_ids": [planta]}, headers=auth)
    assert r.status_code == 400


def test_cancelar_libera_la_mesa_y_editar_revisa_choques(client, auth, rest):
    a = _reserve(client, auth, rest).json()
    start = now_local() + timedelta(hours=2)
    assert _reserve(client, auth, rest, start=start).status_code == 400
    r = client.post(f"/api/reservations/{a['id']}/status", json={"status": "Cancelada", "reason": "llamaron"}, headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "Cancelada"
    b = _reserve(client, auth, rest, start=start).json()
    c = _reserve(client, auth, rest, mesas=("3",), start=start).json()
    body = {"name": c["name"], "guests": 4, "starts_at": _iso(start), "table_ids": [rest["mesas"]["1"]]}
    assert client.put(f"/api/reservations/{c['id']}", json=body, headers=auth).status_code == 400  # se pasaría a la mesa de b
    body["table_ids"] = [rest["mesas"]["3"]]
    body["guests"] = 6
    r = client.put(f"/api/reservations/{c['id']}", json=body, headers=auth)
    assert r.status_code == 200 and r.json()["guests"] == 6
    assert client.post(f"/api/reservations/{a['id']}/status", json={"status": "Confirmada"}, headers=auth).status_code == 400  # ya cancelada
    assert client.post(f"/api/reservations/{b['id']}/status", json={"status": "No llegó"}, headers=auth).status_code == 400  # todavía no es la hora


def test_sentar_reserva_abre_la_cuenta_y_el_plano_avisa(client, auth, rest):
    res = _reserve(client, auth, rest, start=now_local() + timedelta(minutes=30)).json()
    mesa1 = next(i for i in client.get("/api/salons", headers=auth).json()[0]["items"] if i["name"] == "1")
    assert mesa1["reservation"]["id"] == res["id"] and mesa1["tab"] is None
    mesa3 = next(i for i in client.get("/api/salons", headers=auth).json()[0]["items"] if i["name"] == "3")
    assert mesa3["reservation"] is None

    # si la mesa está ocupada no se puede sentar ahí
    other = open_tab(client, auth, rest, "1")
    assert client.post(f"/api/reservations/{res['id']}/seat", json={}, headers=auth).status_code == 400
    # se sienta en otra mesa
    r = client.post(f"/api/reservations/{res['id']}/seat", json={"table_ids": [rest["mesas"]["3"]]}, headers=auth)
    assert r.status_code == 200, r.text
    tab = r.json()["tab"]
    assert tab["name"] == "Familia Pérez" and tab["guests"] == 4 and tab["reservation_id"] == res["id"] and tab["tables"][0]["name"] == "3"
    assert r.json()["reservation"]["status"] == "Sentada" and r.json()["reservation"]["tab_id"] == tab["id"]
    assert client.post(f"/api/reservations/{res['id']}/seat", json={}, headers=auth).status_code == 400  # ya sentada
    assert other["id"] != tab["id"]


def test_mesero_reserva_cocina_no(client, auth, login, rest):
    mesero = make_user(client, auth, login, "Mesero", "Mario")
    cocina = make_user(client, auth, login, "Cocina", "Chef")
    assert _reserve(client, mesero, rest).status_code == 200
    assert _reserve(client, cocina, rest, mesas=("3",)).status_code == 403
    assert client.get("/api/reservations", headers=cocina).status_code == 403
