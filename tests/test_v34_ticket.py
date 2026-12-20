"""v1.1: el ticket de pago sale en la impresora térmica de caja al cobrar (ESC/POS por IP), con el formato del ticket de la pantalla."""
import re

from test_r2_salon import add, open_tab, rest  # noqa: F401  (fixture)
from test_r3_cocina import FakePrinter, printers  # noqa: F401  (fixture)

from app import cocina


def _caja(client, auth, printer, **extra):
    r = client.put("/api/printers", json={"station": "caja", "host": "127.0.0.1", "port": printer.port, **extra}, headers=auth)
    assert r.status_code == 200, r.text


def _pay(client, auth, tab, **extra):
    total = client.get(f"/api/tabs/{tab['id']}", headers=auth).json()["total"]
    r = client.post(f"/api/tabs/{tab['id']}/pay", json={"payments": [{"method": "Efectivo", "amount": total}], **extra}, headers=auth)
    assert r.status_code == 200, r.text
    return r.json()


def test_al_cobrar_sale_el_ticket_en_la_caja(client, auth, rest, printers):  # noqa: F811
    cocina_p, caja = printers(), printers()
    client.put("/api/printers", json={"station": "cocina", "host": "127.0.0.1", "port": cocina_p.port}, headers=auth)
    _caja(client, auth, caja)
    t = open_tab(client, auth, rest)
    add(client, auth, t, rest["burger"], 2)
    add(client, auth, t, rest["cola"], 1)
    assert client.post(f"/api/tabs/{t['id']}/send", headers=auth).status_code == 200
    r = _pay(client, auth, t, received=500)
    assert r["receipt"] == {"configured": True, "printed": True, "error": ""}
    text = caja.text(0)
    doc = r["document"]
    for piece in (doc["number"], "Hamburguesa", "Refresco", "2 x L 100.00", "L 200.00", "ISV 15%", f"TOTAL L {doc['total']:,.2f}", "Efectivo",
                  "Recibido L 500.00", "CAI", "Fecha límite de emisión", "beneficio de todos"):
        assert piece in text, piece
    plain = re.sub(r"\x1b[@a-zA-Z!-~][\x00-\x13]?|\x1d[!V][\x00-\x41]\x03?|\x1dV\x41\x03", "", text)
    assert all(len(line) <= cocina.WIDTH for line in plain.splitlines() if "TOTAL" not in line), [x for x in plain.splitlines() if len(x) > cocina.WIDTH]
    assert caja.jobs(1)[0].endswith(b"\x1dV\x41\x03")  # corta el papel
    assert "Hamburguesa" in cocina_p.text(0) and "TOTAL" not in cocina_p.text(0)  # la comanda sigue yendo a cocina, sin montos
    # reimprimir desde Ventas
    r2 = client.post(f"/api/documents/{doc['id']}/ticket", headers=auth)
    assert r2.status_code == 200 and len(caja.jobs(2)) == 2


def test_sin_impresora_de_caja_el_cobro_sigue_igual(client, auth, rest):
    t = open_tab(client, auth, rest)
    add(client, auth, t, rest["cola"], 1)
    client.post(f"/api/tabs/{t['id']}/send", headers=auth)
    r = _pay(client, auth, t)
    assert r["receipt"] == {"configured": False, "printed": False, "error": ""} and r["closed"]
    r2 = client.post(f"/api/documents/{r['document']['id']}/ticket", headers=auth)
    assert r2.status_code == 400 and "impresora de caja configurada" in r2.json()["detail"]


def test_impresora_de_caja_apagada_no_frena_el_cobro(client, auth, rest, printers):  # noqa: F811
    caja = printers()
    _caja(client, auth, caja)
    caja.stop()  # se apagó la impresora
    t = open_tab(client, auth, rest)
    add(client, auth, t, rest["cola"], 1)
    client.post(f"/api/tabs/{t['id']}/send", headers=auth)
    r = _pay(client, auth, t)
    assert r["closed"] and r["receipt"]["configured"] and not r["receipt"]["printed"] and r["receipt"]["error"]
    assert client.post(f"/api/documents/{r['document']['id']}/ticket", headers=auth).status_code == 502


def test_caja_no_es_una_estacion_de_cocina(client, auth, rest):
    r = client.post("/api/products", json={"sku": "X-CAJA", "name": "Algo", "kind": "platillo", "station": "caja", "price": 10, "tax_treatment": "gravado15"}, headers=auth)
    assert r.status_code in (400, 422)


def test_formato_del_ticket():
    d = {"kind": "factura", "kind_label": "Factura", "number": "001-001-01-00000001", "issued_at": "2026-12-19T20:12:00", "client": "Consumidor final", "rtn": "",
         "user": "Luis Mendoza", "items": [{"description": "BEB-CERV Cerveza nacional · Happy hour −20%", "qty": 2, "price": 44, "discount": 0, "total": 88},
                                            {"description": "PL-NACHOS Nachos con queso y un nombre muy largo que no cabe en una sola línea del papel", "qty": 1, "price": 110, "discount": 0, "total": 110}],
         "gravado_15": 172.17, "isv_15": 25.83, "gravado_18": 0, "isv_18": 0, "exento": 0, "exonerado": 0, "total": 198, "discount": 0,
         "amount_words": "Ciento noventa y ocho lempiras con 00/100", "payments": [{"method": "Efectivo", "amount": 198, "note": "Recibido L 200.00 · cambio L 2.00"}],
         "cai": "A1B2C3", "range_label": "001-001-01-00000001 al 001-001-01-00999999", "limit_date": "2027-10-15"}
    text = cocina.render_receipt(d, {"name": "Restaurante Demo", "address": "Tegucigalpa, Honduras", "rtn": "08019999123456"}).decode("cp858")
    assert "Happy hour" in text and "-20%" in text and "?" not in text.replace("¿", "")  # sin signos que la impresora no tiene
    assert "19/12/2026 20:12" in text and "15/10/2027" in text and "TOTAL L 198.00" in text and "cambio L 2.00" in text
    assert "una sola línea" in text  # el nombre largo se parte, no se corta
