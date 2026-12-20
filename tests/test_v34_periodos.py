"""v1.1: cierre de período (mes contable): congela lo del mes, se cierra en orden y solo un Master reabre el último."""
from datetime import date, datetime, timedelta

from test_api import invoice, line, make_user, product
from test_v29_cxp import purchase

from app.main import CashShift, Document, Purchase, SessionLocal, today_local


def _month(d: date) -> str:
    return d.strftime("%Y-%m")


def _prev(d: date, n: int = 1) -> date:
    d = d.replace(day=1)
    for _ in range(n):
        d = (d - timedelta(days=1)).replace(day=1)
    return d


LAST = _month(_prev(today_local()))
TWO_AGO = _month(_prev(today_local(), 2))


def _move_to(model, rid, when: datetime):
    db = SessionLocal()
    try:
        db.get(model, rid).issued_at = when
        db.commit()
    finally:
        db.close()


def _in_last_month() -> datetime:
    return datetime.combine(_prev(today_local()).replace(day=10), datetime.min.time()) + timedelta(hours=11)


def _close(client, auth, period, password="comandia123"):
    return client.post("/api/periods/close", json={"period": period, "password": password}, headers=auth)


def test_vista_previa_y_resumen_congelado(client, auth):
    p = product(client, auth, "CEM-050")
    f = invoice(client, auth, [line(p, 2)]).json()
    _move_to(Document, f["id"], _in_last_month())
    info = client.get("/api/periods", headers=auth).json()
    assert info["closed_through"] is None and info["next"] == LAST
    prev = client.get(f"/api/periods/{LAST}/preview", headers=auth).json()
    assert prev["blockers"] == [] and prev["summary"]["sales"]["invoices"] >= 1 and prev["summary"]["sales"]["isv"] > 0

    assert _close(client, auth, LAST, "mala").status_code == 400
    r = _close(client, auth, LAST)
    assert r.status_code == 200, r.text
    frozen = r.json()["summary"]
    assert r.json()["status"] == "Cerrado" and frozen["sales"]["net_total"] == prev["summary"]["sales"]["net_total"]
    info = client.get("/api/periods", headers=auth).json()
    assert info["closed_through"].startswith(LAST) and info["next"] is None  # el mes actual todavía no termina
    assert "Cerró período" in [x["action"] for x in client.get("/api/audit", headers=auth).json()["rows"]]


def test_no_se_anula_lo_de_un_mes_cerrado_y_el_master_reabre(client, auth, login):
    p = product(client, auth, "CEM-050")
    old = invoice(client, auth, [line(p, 1)]).json()
    new = invoice(client, auth, [line(p, 1)]).json()
    _move_to(Document, old["id"], _in_last_month())
    assert _close(client, auth, LAST).status_code == 200

    r = client.post(f"/api/documents/{old['id']}/void", headers=auth)
    assert r.status_code == 400 and "período ya está cerrado" in r.json()["detail"]
    assert client.get(f"/api/documents/{old['id']}", headers=auth).json()["document"]["status"] != "Anulada"
    assert client.post(f"/api/documents/{new['id']}/void", headers=auth).status_code == 200  # lo de este mes sí

    # una nota de crédito de hoy sí corrige la factura del mes cerrado
    nota = invoice(client, auth, [line(p, 1)], kind="nota", ref_document_id=old["id"])
    assert nota.status_code == 200, nota.text

    # el contador cierra pero no reabre; el Master reabre con motivo y clave
    con = make_user(client, auth, login, "Contador")
    body = {"password": "comandia123", "reason": "Faltó registrar una compra"}
    assert client.post(f"/api/periods/{LAST}/reopen", json=body, headers=con).status_code == 403
    assert client.post(f"/api/periods/{LAST}/reopen", json={**body, "reason": "x"}, headers=auth).status_code == 422
    r = client.post(f"/api/periods/{LAST}/reopen", json=body, headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "Reabierto" and r.json()["reopen_reason"] == body["reason"]
    assert client.get("/api/periods", headers=auth).json()["closed_through"] is None
    assert client.post(f"/api/periods/{LAST}/reopen", json=body, headers=auth).status_code == 400  # ya está abierto
    # se vuelve a cerrar el mismo mes
    assert _close(client, auth, LAST).status_code == 200


def test_compras_del_mes_cerrado(client, auth):
    recibida = purchase(client, auth, terms="Contado")
    pendiente = purchase(client, auth, terms="Contado", status="Pendiente")
    for pid in (recibida["id"], pendiente["id"]):
        _move_to(Purchase, pid, _in_last_month())
    prev = client.get(f"/api/periods/{LAST}/preview", headers=auth).json()
    assert any("pendiente" in w for w in prev["warnings"])
    assert _close(client, auth, LAST).status_code == 200
    r = client.post(f"/api/purchases/{recibida['id']}/void", headers=auth)
    assert r.status_code == 400 and "cerrado" in r.json()["detail"]
    assert client.post(f"/api/purchases/{pendiente['id']}/receive", headers=auth).status_code == 400
    assert client.post(f"/api/purchases/{pendiente['id']}/void", headers=auth).status_code == 200  # una orden no recibida no está en el libro


def test_orden_mes_actual_y_turno_abierto(client, auth, login):
    assert _close(client, auth, _month(today_local())).status_code == 400  # el mes no ha terminado
    assert _close(client, auth, "2026-13").status_code == 400
    assert client.get("/api/periods/2026-1/preview", headers=auth).status_code == 400
    # un turno de caja abierto bloquea el cierre
    caja = make_user(client, auth, login, "Cajero")
    sh = client.post("/api/shifts/open", json={"opening": 100}, headers=caja)
    assert sh.status_code == 200
    assert client.get(f"/api/periods/{LAST}/preview", headers=auth).json()["blockers"] == []  # un turno abierto hoy no toca el mes pasado
    db = SessionLocal()
    try:
        db.get(CashShift, sh.json()["id"]).opened_at = _in_last_month()  # quedó abierto desde el mes pasado
        db.commit()
    finally:
        db.close()
    r = _close(client, auth, LAST)
    assert r.status_code == 400 and "turnos de caja abiertos" in r.json()["detail"]


def test_se_cierra_en_orden(client, auth):
    assert _close(client, auth, TWO_AGO).status_code == 200  # el primer cierre puede ser cualquier mes ya terminado
    assert _close(client, auth, TWO_AGO).status_code == 400  # ya cerrado
    assert client.get("/api/periods", headers=auth).json()["next"] == LAST
    assert _close(client, auth, LAST).status_code == 200
    # solo se reabre el último
    body = {"password": "comandia123", "reason": "Revisión del contador"}
    assert client.post(f"/api/periods/{TWO_AGO}/reopen", json=body, headers=auth).status_code == 400
    assert client.post(f"/api/periods/{LAST}/reopen", json=body, headers=auth).status_code == 200
    assert client.get("/api/periods", headers=auth).json()["closed_through"].startswith(TWO_AGO)


def test_permisos_del_cierre(client, auth, login):
    cajero = make_user(client, auth, login, "Cajero", "Caja 2")
    con = make_user(client, auth, login, "Contador", "Conta 2")
    assert client.get("/api/periods", headers=cajero).status_code == 403
    assert _close(client, cajero, LAST).status_code == 403
    assert client.get("/api/periods", headers=con).status_code == 200
