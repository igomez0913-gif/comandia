"""Comandia · servicio fuera de la mesa: reservas, pedidos para llevar y a domicilio.

- Reservas: a nombre de quién, cuántos, cuándo y en qué mesas. Dos reservas activas no pueden ocupar la misma mesa en horarios que se cruzan.
  Al llegar el cliente, «Sentar» abre la cuenta en esas mesas con su nombre y comensales.
- Para llevar y a domicilio: son cuentas sin mesa (`Tab.kind`) que se piden, se envían a cocina y se cobran igual que en el salón;
  aquí se lleva su entrega (pendiente → listo → en camino → entregado) y el tablero con lo que falta por despachar.

Se carga al final de app/main.py, después de app/salon.py."""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, or_
from sqlalchemy.orm import Session, relationship

from app.main import Base, User, app, audit, get_db, next_seq_number, now_local, require, today_local
from app.salon import DELIVERY_FLOW, FloorItem, Tab, TabTable, _claim_tables, _default_warehouse, _get_tab, _need_open, _tab_out, local_naive

RES_ACTIVE = ("Pendiente", "Confirmada")  # reservas que todavía apartan la mesa
RES_STATES = ("Pendiente", "Confirmada", "Sentada", "Cancelada", "No llegó")
RES_DEFAULT_MINUTES = 120
RES_SOON_MINUTES = 90  # el plano avisa de una reserva que empieza dentro de este tiempo
RES_GRACE_MINUTES = 30  # una reserva sigue apartando la mesa este tiempo después de su hora (por si el cliente llega tarde)


# ───────────────────────── Modelos ─────────────────────────
class Reservation(Base):
    __tablename__ = "reservations"
    id = Column(Integer, primary_key=True)
    number = Column(String(16), unique=True, nullable=False)
    name = Column(String(120), nullable=False)
    phone = Column(String(30), default="")
    guests = Column(Integer, default=2)
    starts_at = Column(DateTime, nullable=False)  # hora de Honduras, como todo lo que se guarda
    minutes = Column(Integer, default=RES_DEFAULT_MINUTES)  # cuánto tiempo aparta las mesas
    status = Column(String(12), default="Pendiente")
    notes = Column(String(255), default="")
    tab_id = Column(Integer, nullable=True)  # la cuenta que se abrió al sentarlo
    created_at = Column(DateTime, default=now_local)
    created_by = Column(String(120), default="")
    tables = relationship("ReservationTable", cascade="all, delete-orphan")


class ReservationTable(Base):
    __tablename__ = "reservation_tables"
    id = Column(Integer, primary_key=True)
    reservation_id = Column(Integer, ForeignKey("reservations.id"), nullable=False)
    table_id = Column(Integer, ForeignKey("floor_items.id"), nullable=False)
    table = relationship("FloorItem")


# ───────────────────────── Reservas ─────────────────────────
def _ends_at(r: Reservation) -> datetime:
    return r.starts_at + timedelta(minutes=r.minutes or RES_DEFAULT_MINUTES)


def _res_out(r: Reservation) -> dict:
    return {"id": r.id, "number": r.number, "name": r.name, "phone": r.phone or "", "guests": r.guests, "starts_at": r.starts_at.isoformat(),
            "ends_at": _ends_at(r).isoformat(), "minutes": r.minutes, "status": r.status, "notes": r.notes or "", "tab_id": r.tab_id,
            "tables": [{"id": x.table_id, "name": x.table.name if x.table else ""} for x in r.tables],
            "seats": sum((x.table.seats or 0) for x in r.tables if x.table),
            "late": r.status in RES_ACTIVE and now_local() > r.starts_at + timedelta(minutes=15)}


def next_reservation_of_table(db: Session, table_id: int) -> Optional[dict]:
    """La próxima reserva activa de una mesa si empieza pronto (para pintarla en el plano), o None."""
    now = now_local()
    r = (db.query(Reservation).join(ReservationTable, ReservationTable.reservation_id == Reservation.id)
         .filter(ReservationTable.table_id == table_id, Reservation.status.in_(RES_ACTIVE),
                 Reservation.starts_at <= now + timedelta(minutes=RES_SOON_MINUTES), Reservation.starts_at >= now - timedelta(minutes=RES_GRACE_MINUTES))
         .order_by(Reservation.starts_at).first())
    if not r:
        return None
    return {"id": r.id, "number": r.number, "name": r.name, "guests": r.guests, "starts_at": r.starts_at.isoformat(),
            "minutes_to": int((r.starts_at - now).total_seconds() // 60)}


def _check_tables(db: Session, table_ids: list) -> list:
    if len(set(table_ids)) != len(table_ids):
        raise HTTPException(400, "Una mesa está repetida")
    rows = db.query(FloorItem).filter(FloorItem.id.in_(table_ids or [0])).order_by(FloorItem.id).with_for_update().all()
    if len(rows) != len(table_ids):
        raise HTTPException(400, "Mesa no encontrada")
    for t in rows:
        if t.kind != "mesa" or not t.active:
            raise HTTPException(400, f"«{t.name or t.id}» no es una mesa")
    return rows


def _check_overlap(db: Session, table_ids: list, starts: datetime, minutes: int, skip_id: Optional[int] = None):
    """Dos reservas activas no pueden apartar la misma mesa en horarios que se cruzan. Las mesas se bloquean antes (_check_tables),
    así dos personas que reservan la misma mesa a la vez no pasan las dos esta revisión."""
    if not table_ids:
        return
    ends = starts + timedelta(minutes=minutes)
    q = (db.query(Reservation).join(ReservationTable, ReservationTable.reservation_id == Reservation.id)
         .filter(ReservationTable.table_id.in_(table_ids), Reservation.status.in_(RES_ACTIVE),
                 Reservation.starts_at < ends, Reservation.starts_at > starts - timedelta(hours=24)))
    if skip_id:
        q = q.filter(Reservation.id != skip_id)
    for other in q.all():
        if _ends_at(other) > starts:
            mesas = ", ".join(x.table.name for x in other.tables if x.table and x.table_id in table_ids)
            raise HTTPException(400, f"La mesa {mesas} ya está reservada a nombre de {other.name} de {other.starts_at:%H:%M} a {_ends_at(other):%H:%M} ({other.number})")


class ReservationIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=30)
    guests: int = Field(default=2, ge=1, le=200)
    starts_at: datetime
    minutes: int = Field(default=RES_DEFAULT_MINUTES, ge=15, le=720)
    table_ids: list[int] = Field(default_factory=list, max_length=12)  # vacío = todavía sin mesa asignada
    notes: str = Field(default="", max_length=255)


def _validate(body: ReservationIn) -> datetime:
    if not body.name.strip():
        raise HTTPException(400, "Escribe a nombre de quién es la reserva")
    starts = local_naive(body.starts_at).replace(second=0, microsecond=0)
    if starts < now_local() - timedelta(minutes=RES_GRACE_MINUTES):
        raise HTTPException(400, "La hora de la reserva ya pasó")
    if starts > now_local() + timedelta(days=366):
        raise HTTPException(400, "La reserva es para dentro de más de un año")
    return starts


def _warnings(rows: list, guests: int) -> list:
    seats = sum(t.seats or 0 for t in rows)
    return [f"Las mesas elegidas tienen {seats} sillas para {guests} personas"] if rows and seats < guests else []


@app.get("/api/reservations")
def list_reservations(day: Optional[date] = None, days: int = Query(default=1, ge=1, le=62), status: str = "", db: Session = Depends(get_db),
                      user: User = Depends(require("mesas", "cobrar"))):
    start = datetime.combine(day or today_local(), datetime.min.time())
    q = db.query(Reservation).filter(Reservation.starts_at >= start, Reservation.starts_at < start + timedelta(days=days))
    if status:
        q = q.filter(Reservation.status == status)
    return [_res_out(r) for r in q.order_by(Reservation.starts_at, Reservation.id).limit(500).all()]


@app.get("/api/reservations/{rid}")
def get_reservation(rid: int, db: Session = Depends(get_db), user: User = Depends(require("mesas", "cobrar"))):
    return _res_out(_get_res(db, rid))


def _get_res(db: Session, rid: int, lock: bool = False) -> Reservation:
    q = db.query(Reservation).filter(Reservation.id == rid)
    r = (q.with_for_update() if lock else q).first()
    if not r:
        raise HTTPException(404, "Reserva no encontrada")
    return r


@app.post("/api/reservations")
def create_reservation(body: ReservationIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    starts = _validate(body)
    rows = _check_tables(db, body.table_ids)
    _check_overlap(db, body.table_ids, starts, body.minutes)
    r = Reservation(number=next_seq_number(db, Reservation, Reservation.number, "RS-", 6), name=body.name.strip(), phone=body.phone.strip(), guests=body.guests,
                    starts_at=starts, minutes=body.minutes, notes=body.notes.strip(), status="Pendiente", created_at=now_local(), created_by=user.name)
    for tid in body.table_ids:
        r.tables.append(ReservationTable(table_id=tid))
    db.add(r)
    db.flush()
    audit(db, user, "Registró reserva", f"{r.number} · {r.name} · {r.guests} persona(s) · {starts:%d/%m/%Y %H:%M}"
          + (f" · mesa(s) {', '.join(t.name for t in rows)}" if rows else ""), "reserva", r.id)
    db.commit()
    return {**_res_out(r), "warnings": _warnings(rows, r.guests)}


@app.put("/api/reservations/{rid}")
def update_reservation(rid: int, body: ReservationIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    r = _get_res(db, rid, lock=True)
    if r.status not in RES_ACTIVE:
        raise HTTPException(400, f"La reserva {r.number} ya está {r.status.lower()}: no se cambia")
    starts = _validate(body)
    rows = _check_tables(db, body.table_ids)
    _check_overlap(db, body.table_ids, starts, body.minutes, skip_id=r.id)
    before = f"{r.starts_at:%d/%m %H:%M} · {r.guests} p."
    r.name, r.phone, r.guests, r.starts_at, r.minutes, r.notes = body.name.strip(), body.phone.strip(), body.guests, starts, body.minutes, body.notes.strip()
    r.tables.clear()
    db.flush()
    for tid in body.table_ids:
        r.tables.append(ReservationTable(table_id=tid))
    db.flush()
    audit(db, user, "Cambió reserva", f"{r.number} · {r.name} · {before} → {starts:%d/%m %H:%M} · {r.guests} p.", "reserva", r.id)
    db.commit()
    return {**_res_out(r), "warnings": _warnings(rows, r.guests)}


class ResStatusIn(BaseModel):
    status: str = Field(max_length=12)
    reason: str = Field(default="", max_length=200)


@app.post("/api/reservations/{rid}/status")
def set_reservation_status(rid: int, body: ResStatusIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    """Confirmar, cancelar o marcar que no llegó. «Sentada» solo se pone al sentar al cliente (abre su cuenta)."""
    r = _get_res(db, rid, lock=True)
    if body.status not in ("Pendiente", "Confirmada", "Cancelada", "No llegó"):
        raise HTTPException(400, "Estado no válido")
    if r.status not in RES_ACTIVE:
        raise HTTPException(400, f"La reserva {r.number} ya está {r.status.lower()}")
    if body.status == "No llegó" and now_local() < r.starts_at:
        raise HTTPException(400, "Todavía no es la hora de la reserva")
    audit(db, user, "Cambió estado de reserva", f"{r.number} · {r.name}: {r.status} → {body.status}" + (f" · {body.reason.strip()}" if body.reason.strip() else ""), "reserva", r.id)
    r.status = body.status
    db.commit()
    return _res_out(r)


class SeatIn(BaseModel):
    table_ids: Optional[list[int]] = Field(default=None, max_length=12)  # vacío = las mesas de la reserva
    warehouse_id: Optional[int] = None


@app.post("/api/reservations/{rid}/seat")
def seat_reservation(rid: int, body: SeatIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    """El cliente llegó: se abre su cuenta en las mesas de la reserva (o en las que se elijan) con su nombre y comensales."""
    r = _get_res(db, rid, lock=True)
    if r.status not in RES_ACTIVE:
        raise HTTPException(400, f"La reserva {r.number} ya está {r.status.lower()}")
    table_ids = body.table_ids if body.table_ids else [x.table_id for x in r.tables]
    if not table_ids:
        raise HTTPException(400, "Elige la mesa donde se sienta el cliente")
    _claim_tables(db, table_ids)  # libres y sin otra cuenta abierta
    t = Tab(number=next_seq_number(db, Tab, Tab.number, "CU-", 6), name=r.name, guests=r.guests, warehouse_id=_default_warehouse(db, body.warehouse_id),
            waiter_id=user.id, waiter_name=user.name, notes=r.notes or "", opened_at=now_local(), kind="mesa", phone=r.phone or "", reservation_id=r.id)
    for tid in table_ids:
        t.tables.append(TabTable(table_id=tid))
    db.add(t)
    db.flush()
    r.status, r.tab_id = "Sentada", t.id
    audit(db, user, "Sentó reserva", f"{r.number} · {r.name} → cuenta {t.number} · mesa(s) {', '.join(x.table.name for x in t.tables if x.table)}", "reserva", r.id)
    db.commit()
    return {"reservation": _res_out(r), "tab": _tab_out(db, t)}


# ───────────────────────── Para llevar y domicilio ─────────────────────────
class DeliveryIn(BaseModel):
    status: Optional[str] = Field(default=None, max_length=12)
    courier: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=30)
    address: Optional[str] = Field(default=None, max_length=255)
    promised_at: Optional[datetime] = None


@app.put("/api/tabs/{tid}/delivery")
def update_delivery(tid: int, body: DeliveryIn, db: Session = Depends(get_db), user: User = Depends(require("mesas", "cobrar"))):
    """Avanza la entrega de un pedido para llevar o a domicilio, o corrige su repartidor, teléfono, dirección y hora prometida.
    Se puede marcar «entregado» aunque la cuenta ya esté cobrada (pago adelantado) o todavía abierta (pago contra entrega)."""
    t = _get_tab(db, tid, lock=True)
    kind = t.kind or "mesa"
    if kind not in DELIVERY_FLOW:
        raise HTTPException(400, f"La cuenta {t.number} es del salón: no tiene entrega")
    if t.status == "Unida":
        raise HTTPException(400, f"La cuenta {t.number} se unió a otra")
    changes = []
    if body.courier is not None and body.courier.strip() != (t.courier or ""):
        changes.append(f"repartidor {body.courier.strip() or '—'}")
        t.courier = body.courier.strip()
    if body.phone is not None and body.phone.strip() != (t.phone or ""):
        changes.append("teléfono")
        t.phone = body.phone.strip()
    if body.address is not None and body.address.strip() != (t.address or ""):
        if kind == "domicilio" and not body.address.strip():
            raise HTTPException(400, "El pedido a domicilio necesita la dirección de entrega")
        changes.append("dirección")
        t.address = body.address.strip()
    if body.promised_at is not None:
        t.promised_at = local_naive(body.promised_at)
        changes.append(f"para las {t.promised_at:%H:%M}")
    if body.status is not None and body.status != (t.delivery_status or "pendiente"):
        flow = DELIVERY_FLOW[kind]
        if body.status not in flow:
            raise HTTPException(400, f"Estado de entrega no válido para un pedido {'para llevar' if kind == 'llevar' else 'a domicilio'}: {', '.join(flow)}")
        current = t.delivery_status or "pendiente"
        if current == "entregado":
            raise HTTPException(400, f"El pedido {t.number} ya se entregó")
        if body.status == "en_camino" and not (t.courier or "").strip():
            raise HTTPException(400, "Escribe quién lleva el pedido antes de despacharlo")
        if flow.index(body.status) < flow.index(current) and body.status != "pendiente":
            raise HTTPException(400, f"El pedido ya está {current.replace('_', ' ')}")
        now = now_local()
        if body.status == "en_camino":
            t.dispatched_at = now
        if body.status == "entregado":
            t.delivered_at = now
            if kind == "domicilio" and t.dispatched_at is None:
                t.dispatched_at = now
        changes.append(f"{current.replace('_', ' ')} → {body.status.replace('_', ' ')}")
        t.delivery_status = body.status
    if changes:
        audit(db, user, "Actualizó entrega", f"{t.number} · " + " · ".join(changes), "cuenta", t.id)
    db.commit()
    return _tab_out(db, t)


@app.get("/api/orders")
def orders_board(kind: str = "", db: Session = Depends(get_db), user: User = Depends(require("mesas", "cobrar", "cocina"))):
    """Tablero de pedidos para llevar y a domicilio: lo que falta por entregar (lo prometido primero) y lo entregado hoy."""
    kinds = [kind] if kind in DELIVERY_FLOW else list(DELIVERY_FLOW)
    today = datetime.combine(today_local(), datetime.min.time())
    rows = (db.query(Tab).filter(Tab.kind.in_(kinds), Tab.status != "Unida")
            .filter(or_(Tab.delivery_status != "entregado", Tab.delivered_at >= today))
            .filter(or_(Tab.status == "Abierta", Tab.opened_at >= today - timedelta(days=1)))
            .order_by(Tab.id.desc()).limit(300).all())
    pending = [t for t in rows if (t.delivery_status or "pendiente") != "entregado"]
    pending.sort(key=lambda t: (t.promised_at is None, t.promised_at or t.opened_at, t.id))
    done = [t for t in rows if t.delivery_status == "entregado"]
    return {"pending": [_tab_out(db, t, detail=False) for t in pending], "delivered": [_tab_out(db, t, detail=False) for t in done],
            "unpaid_delivered": sum(1 for t in done if t.status == "Abierta")}


# ───────────────────────── Lista de espera ─────────────────────────
WAIT_ACTIVE = "Esperando"
WAIT_STATES = ("Esperando", "Sentado", "Se fue", "Cancelado")


class WaitlistEntry(Base):
    """Clientes que llegan sin reserva y esperan mesa: en orden de llegada, con el tiempo que se les dijo."""
    __tablename__ = "waitlist"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    phone = Column(String(30), default="")
    guests = Column(Integer, default=2)
    quoted_minutes = Column(Integer, default=0)  # cuánto se le dijo que esperaría
    notes = Column(String(255), default="")
    status = Column(String(12), default=WAIT_ACTIVE)
    created_at = Column(DateTime, default=now_local)
    created_by = Column(String(120), default="")
    seated_at = Column(DateTime, nullable=True)
    tab_id = Column(Integer, nullable=True)


def _wait_out(w: WaitlistEntry, position: Optional[int] = None) -> dict:
    now = now_local()
    waited = int(((w.seated_at or now) - w.created_at).total_seconds() // 60) if w.created_at else 0
    return {"id": w.id, "name": w.name, "phone": w.phone or "", "guests": w.guests, "quoted_minutes": w.quoted_minutes, "notes": w.notes or "",
            "status": w.status, "created_at": w.created_at.isoformat() if w.created_at else None, "waited_minutes": waited, "position": position,
            "over_quote": w.status == WAIT_ACTIVE and bool(w.quoted_minutes) and waited > w.quoted_minutes, "tab_id": w.tab_id}


class WaitIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=30)
    guests: int = Field(default=2, ge=1, le=100)
    quoted_minutes: int = Field(default=0, ge=0, le=600)
    notes: str = Field(default="", max_length=255)


@app.get("/api/waitlist")
def list_waitlist(db: Session = Depends(get_db), user: User = Depends(require("mesas", "cobrar"))):
    """Quién espera mesa (en orden de llegada) y lo resuelto hoy. Trae el promedio de espera de hoy para dar un tiempo realista."""
    today = datetime.combine(today_local(), datetime.min.time())
    waiting = db.query(WaitlistEntry).filter(WaitlistEntry.status == WAIT_ACTIVE).order_by(WaitlistEntry.created_at, WaitlistEntry.id).all()
    done = (db.query(WaitlistEntry).filter(WaitlistEntry.status != WAIT_ACTIVE, WaitlistEntry.created_at >= today)
            .order_by(WaitlistEntry.id.desc()).limit(100).all())
    seated = [w for w in done if w.status == "Sentado" and w.seated_at]
    avg = round(sum((w.seated_at - w.created_at).total_seconds() / 60 for w in seated) / len(seated)) if seated else None
    return {"waiting": [_wait_out(w, i + 1) for i, w in enumerate(waiting)], "done": [_wait_out(w) for w in done], "average_wait_minutes": avg}


@app.post("/api/waitlist")
def add_waitlist(body: WaitIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    if not body.name.strip():
        raise HTTPException(400, "Escribe el nombre de quien espera")
    w = WaitlistEntry(name=body.name.strip(), phone=body.phone.strip(), guests=body.guests, quoted_minutes=body.quoted_minutes, notes=body.notes.strip(),
                      status=WAIT_ACTIVE, created_at=now_local(), created_by=user.name)
    db.add(w)
    db.flush()
    audit(db, user, "Anotó en lista de espera", f"{w.name} · {w.guests} persona(s)" + (f" · {w.quoted_minutes} min" if w.quoted_minutes else ""), "espera", w.id)
    db.commit()
    pos = db.query(WaitlistEntry).filter(WaitlistEntry.status == WAIT_ACTIVE, WaitlistEntry.id <= w.id).count()
    return _wait_out(w, pos)


class WaitStatusIn(BaseModel):
    status: str = Field(max_length=12)


@app.post("/api/waitlist/{wid}/status")
def set_wait_status(wid: int, body: WaitStatusIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    w = db.query(WaitlistEntry).filter(WaitlistEntry.id == wid).with_for_update().first()
    if not w:
        raise HTTPException(404, "No está en la lista de espera")
    if body.status not in ("Se fue", "Cancelado"):
        raise HTTPException(400, "Estado no válido (para sentarlo usa «Sentar»)")
    if w.status != WAIT_ACTIVE:
        raise HTTPException(400, f"{w.name} ya no está esperando ({w.status.lower()})")
    w.status = body.status
    audit(db, user, "Sacó de la lista de espera", f"{w.name} · {body.status}", "espera", w.id)
    db.commit()
    return _wait_out(w)


@app.post("/api/waitlist/{wid}/seat")
def seat_waitlist(wid: int, body: SeatIn, db: Session = Depends(get_db), user: User = Depends(require("mesas"))):
    """Se libera una mesa: se abre la cuenta a nombre de quien esperaba."""
    w = db.query(WaitlistEntry).filter(WaitlistEntry.id == wid).with_for_update().first()
    if not w:
        raise HTTPException(404, "No está en la lista de espera")
    if w.status != WAIT_ACTIVE:
        raise HTTPException(400, f"{w.name} ya no está esperando ({w.status.lower()})")
    if not body.table_ids:
        raise HTTPException(400, "Elige la mesa donde se sienta")
    _claim_tables(db, body.table_ids)
    t = Tab(number=next_seq_number(db, Tab, Tab.number, "CU-", 6), name=w.name, guests=w.guests, warehouse_id=_default_warehouse(db, body.warehouse_id),
            waiter_id=user.id, waiter_name=user.name, notes=w.notes or "", opened_at=now_local(), kind="mesa", phone=w.phone or "")
    for tid in body.table_ids:
        t.tables.append(TabTable(table_id=tid))
    db.add(t)
    db.flush()
    w.status, w.seated_at, w.tab_id = "Sentado", now_local(), t.id
    audit(db, user, "Sentó de la lista de espera", f"{w.name} → cuenta {t.number} · mesa(s) {', '.join(x.table.name for x in t.tables if x.table)}", "espera", w.id)
    db.commit()
    return {"entry": _wait_out(w), "tab": _tab_out(db, t)}
