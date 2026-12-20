"""Comandia · asistencia: cada usuario marca su entrada y su salida, y la gerencia ve las horas trabajadas por persona.

- Marcar entrada o salida lo hace cada quien con su propia sesión (no se marca por otro).
- Si alguien olvidó marcar la salida, quien administra usuarios la cierra con la hora real y un motivo; todo queda en la bitácora.

Se carga al final de app/main.py."""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String
from sqlalchemy.orm import Session

from app.main import Base, User, app, audit, current_user, get_db, now_local, require, today_local

MAX_SHIFT_HOURS = 16  # una jornada abierta más de esto se marca como «revisar» (seguramente olvidó marcar la salida)


class TimeClock(Base):
    __tablename__ = "time_clock"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, nullable=False)  # sin llave foránea: borrar un usuario no borra su historial
    user_name = Column(String(120), default="")
    clock_in = Column(DateTime, nullable=False)
    clock_out = Column(DateTime, nullable=True)
    note = Column(String(200), default="")
    fixed_by = Column(String(120), default="")  # quién cerró a mano una salida olvidada


def _minutes(r: TimeClock, now: Optional[datetime] = None) -> int:
    return int(((r.clock_out or now or now_local()) - r.clock_in).total_seconds() // 60)


def _row_out(r: TimeClock, now: Optional[datetime] = None) -> dict:
    mins = _minutes(r, now)
    return {"id": r.id, "user_id": r.user_id, "user_name": r.user_name, "clock_in": r.clock_in.isoformat(),
            "clock_out": r.clock_out.isoformat() if r.clock_out else None, "minutes": mins, "hours": round(mins / 60, 2), "open": r.clock_out is None,
            "check": r.clock_out is None and mins > MAX_SHIFT_HOURS * 60, "note": r.note or "", "fixed_by": r.fixed_by or ""}


def _open_of(db: Session, user_id: int, lock: bool = False) -> Optional[TimeClock]:
    q = db.query(TimeClock).filter(TimeClock.user_id == user_id, TimeClock.clock_out.is_(None))
    return (q.with_for_update() if lock else q).order_by(TimeClock.id.desc()).first()


@app.get("/api/attendance/me")
def my_attendance(db: Session = Depends(get_db), user: User = Depends(current_user)):
    r = _open_of(db, user.id)
    start = datetime.combine(today_local(), datetime.min.time())
    today = db.query(TimeClock).filter(TimeClock.user_id == user.id, TimeClock.clock_in >= start).all()
    return {"open": _row_out(r) if r else None, "today_minutes": sum(_minutes(x) for x in today)}


class ClockIn(BaseModel):
    action: str = Field(pattern="^(entrada|salida)$")
    note: str = Field(default="", max_length=200)


@app.post("/api/attendance/clock")
def clock(body: ClockIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Marca entrada o salida de quien tiene la sesión abierta. Se pide la acción a propósito (no se alterna sola) para que un doble toque no la deshaga."""
    db.query(User).filter(User.id == user.id).with_for_update().first()  # dos toques a la vez no abren dos jornadas
    r = _open_of(db, user.id, lock=True)
    now = now_local()
    if body.action == "entrada":
        if r:
            raise HTTPException(400, f"Ya marcaste tu entrada a las {r.clock_in:%H:%M}")
        r = TimeClock(user_id=user.id, user_name=user.name, clock_in=now, note=body.note.strip())
        db.add(r)
        db.flush()
        audit(db, user, "Marcó entrada", f"{user.name} · {now:%d/%m/%Y %H:%M}", "asistencia", r.id)
    else:
        if not r:
            raise HTTPException(400, "No tienes una entrada marcada")
        r.clock_out = now
        if body.note.strip():
            r.note = ((r.note or "") + " · " + body.note.strip()).strip(" ·")[:200]
        audit(db, user, "Marcó salida", f"{user.name} · {now:%d/%m/%Y %H:%M} · {_minutes(r) / 60:.2f} h", "asistencia", r.id)
    db.commit()
    return _row_out(r)


class FixIn(BaseModel):
    clock_out: datetime
    note: str = Field(min_length=3, max_length=200)


@app.post("/api/attendance/{rid}/close")
def fix_clock_out(rid: int, body: FixIn, db: Session = Depends(get_db), user: User = Depends(require("usuarios"))):
    """Cierra una jornada que quedó abierta (olvidó marcar la salida) con la hora que se acuerde."""
    r = db.query(TimeClock).filter(TimeClock.id == rid).with_for_update().first()
    if not r:
        raise HTTPException(404, "Registro no encontrado")
    if r.clock_out is not None:
        raise HTTPException(400, "Esa jornada ya tiene salida")
    from app.salon import local_naive
    out = local_naive(body.clock_out).replace(second=0, microsecond=0)
    if out <= r.clock_in or out > now_local():
        raise HTTPException(400, "La salida debe ser después de la entrada y no en el futuro")
    r.clock_out, r.fixed_by = out, user.name
    r.note = ((r.note or "") + " · " + body.note.strip()).strip(" ·")[:200]
    audit(db, user, "Cerró jornada olvidada", f"{r.user_name} · entrada {r.clock_in:%d/%m %H:%M} · salida {out:%d/%m %H:%M} · {body.note.strip()}", "asistencia", r.id)
    db.commit()
    return _row_out(r)


@app.get("/api/attendance")
def attendance_report(start: Optional[date] = None, end: Optional[date] = None, user_id: Optional[int] = None,
                      db: Session = Depends(get_db), user: User = Depends(require("usuarios", "reportes"))):
    """Horas por persona en el rango (por defecto, los últimos 7 días). Una jornada todavía abierta cuenta hasta ahora."""
    end = end or today_local()
    start = start or end - timedelta(days=6)
    if end < start:
        raise HTTPException(400, "La fecha final es antes de la inicial")
    if (end - start).days > 92:
        raise HTTPException(400, "Elige un rango de hasta 3 meses")
    q = db.query(TimeClock).filter(TimeClock.clock_in >= datetime.combine(start, datetime.min.time()),
                                   TimeClock.clock_in < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    if user_id:
        q = q.filter(TimeClock.user_id == user_id)
    now = now_local()
    rows = [_row_out(r, now) for r in q.order_by(TimeClock.clock_in, TimeClock.id).all()]
    people: dict = {}
    for r in rows:
        p = people.setdefault(r["user_id"], {"user_id": r["user_id"], "user_name": r["user_name"], "minutes": 0, "days": set(), "open": 0, "check": 0})
        p["minutes"] += r["minutes"]
        p["days"].add(r["clock_in"][:10])
        p["open"] += r["open"]
        p["check"] += r["check"]
    totals = [{**p, "days": len(p["days"]), "hours": round(p["minutes"] / 60, 2)} for p in sorted(people.values(), key=lambda x: x["user_name"])]
    return {"start": start.isoformat(), "end": end.isoformat(), "rows": rows, "people": totals}
