"""Comandia · cierre de período (mes contable).

Cerrar un mes congela lo que ya se declaró o se va a declarar al SAR: desde entonces no se anula ninguna factura, nota ni compra fechada
en ese mes ni en los anteriores, ni se recibe una compra pendiente de esas fechas. Lo que corrige un mes cerrado se hace con documentos
de hoy (nota de crédito, nota de débito, devolución al proveedor), como pide la ley.

- Los meses se cierran en orden y solo cuando ya terminaron. Cerrar uno deja cerrado también todo lo anterior.
- Al cerrar se guarda el resumen del mes (ventas, ISV, cobros, propinas y compras) tal como estaba: el informe del cierre no cambia después.
- Solo un Master puede reabrir, y solo el último mes cerrado, con su clave y un motivo; todo queda en la bitácora.

Se carga al final de app/main.py."""
import json
import re
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Session

from app.main import (
    WITHHOLDING, Base, CashShift, Document, Payment, Purchase, User, app, audit, get_db, money, net_sales, now_local, require, signed_total,
    tips_by_method, today_local, verify_password,
)


class PeriodClose(Base):
    __tablename__ = "period_closes"
    id = Column(Integer, primary_key=True)
    period = Column(String(7), unique=True, nullable=False)  # «2026-11»
    status = Column(String(10), default="Cerrado")  # Cerrado o Reabierto
    closed_at = Column(DateTime, nullable=True)
    closed_by = Column(String(120), default="")
    summary = Column(Text, default="")  # resumen congelado al cerrar (JSON)
    reopened_at = Column(DateTime, nullable=True)
    reopened_by = Column(String(120), default="")
    reopen_reason = Column(String(255), default="")


# ───────────────────────── Fechas ─────────────────────────
def _parse(period: str) -> date:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period or ""):
        raise HTTPException(400, "El período se escribe como AAAA-MM, por ejemplo 2026-11")
    return date(int(period[:4]), int(period[5:]), 1)


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def _bounds(period: str):
    first = _parse(period)
    return datetime.combine(first, datetime.min.time()), datetime.combine(_next_month(first), datetime.min.time())


def _label(period: str) -> str:
    months = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    d = _parse(period)
    return f"{months[d.month - 1]} de {d.year}"


def last_closed(db: Session) -> Optional[str]:
    """El último mes cerrado («AAAA-MM») o None. Como se cierra en orden y solo se reabre el último, todo lo anterior también está cerrado."""
    return db.query(func.max(PeriodClose.period)).filter(PeriodClose.status == "Cerrado").scalar()


def closed_through(db: Session) -> Optional[date]:
    """Último día cerrado, o None si nunca se ha cerrado un mes."""
    p = last_closed(db)
    return _next_month(_parse(p)) - timedelta(days=1) if p else None


def ensure_period_open(db: Session, when: Optional[datetime], what: str):
    """Corta con un mensaje claro si `when` cae en un mes cerrado. `what` dice qué se intentaba, p. ej. «anular la factura 000-001-01-00000012»."""
    if when is None:
        return
    limit = closed_through(db)
    if limit is not None and when.date() <= limit:
        raise HTTPException(400, f"No se puede {what}: es de {_label(when.strftime('%Y-%m'))} y el período ya está cerrado (hasta el "
                                 f"{limit:%d/%m/%Y}). Corrige con un documento de hoy (nota de crédito, nota de débito o devolución) "
                                 f"o pide a un Master que reabra el mes.")


def _next_to_close(db: Session) -> Optional[str]:
    """El mes que toca cerrar: el siguiente al último cerrado, o el mes pasado si nunca se ha cerrado ninguno. None si todavía no termina."""
    last = last_closed(db)
    candidate = _next_month(_parse(last)) if last else _parse((today_local().replace(day=1) - timedelta(days=1)).strftime("%Y-%m"))
    return candidate.strftime("%Y-%m") if candidate < today_local().replace(day=1) else None


# ───────────────────────── Resumen y revisión ─────────────────────────
def period_summary(db: Session, period: str) -> dict:
    start, end = _bounds(period)
    docs = net_sales(db, start, end)
    facturas = [d for d in docs if d.kind == "factura"]
    notas = [d for d in docs if d.kind == "nota"]
    debitos = [d for d in docs if d.kind == "debito"]
    anuladas = db.query(func.count(Document.id)).filter(Document.kind.in_(["factura", "nota", "debito"]), Document.status == "Anulada",
                                                       Document.issued_at >= start, Document.issued_at < end).scalar() or 0
    isv = round(sum(signed_total(d, "isv_15") + signed_total(d, "isv_18") for d in docs), 2)
    payments = {}
    for method, amount in (db.query(Payment.method, func.coalesce(func.sum(Payment.amount), 0))
                           .filter(Payment.created_at >= start, Payment.created_at < end).group_by(Payment.method).all()):
        payments[method] = round(float(amount), 2)
    tips = tips_by_method(db, start, end)
    purchases = db.query(Purchase).filter(Purchase.status == "Recibida", Purchase.issued_at >= start, Purchase.issued_at < end).all()
    return {
        "period": period, "label": _label(period), "from": start.date().isoformat(), "to": (end - timedelta(days=1)).date().isoformat(),
        "sales": {"invoices": len(facturas), "invoices_total": round(sum(money(d.total) for d in facturas), 2),
                  "credit_notes": len(notas), "credit_notes_total": round(sum(money(d.total) for d in notas), 2),
                  "debit_notes": len(debitos), "debit_notes_total": round(sum(money(d.total) for d in debitos), 2),
                  "voided": anuladas, "net_total": round(sum(signed_total(d) for d in docs), 2), "isv": isv,
                  "net_taxable": round(sum(signed_total(d, "gravado_15") + signed_total(d, "gravado_18") for d in docs), 2),
                  "net_exempt": round(sum(signed_total(d, "exento") + signed_total(d, "exonerado") for d in docs), 2)},
        "payments": payments, "payments_total": round(sum(v for k, v in payments.items() if k != WITHHOLDING), 2),
        "tips": {k: round(float(v), 2) for k, v in tips.items()}, "tips_total": round(sum(float(v) for v in tips.values()), 2),
        "purchases": {"count": len(purchases), "total": round(sum(money(p.total) for p in purchases), 2), "isv": round(sum(money(p.isv) for p in purchases), 2)},
    }


def period_checks(db: Session, period: str) -> dict:
    """Lo que impide cerrar (blockers) y lo que conviene revisar antes (warnings)."""
    start, end = _bounds(period)
    blockers, warnings = [], []
    if _parse(period) >= today_local().replace(day=1):
        blockers.append(f"{_label(period).capitalize()} todavía no termina: se cierra a partir del 1 del mes siguiente.")
    last = last_closed(db)
    if last and period <= last:
        blockers.append(f"{_label(period).capitalize()} ya está cerrado.")
    elif last and period != _next_month(_parse(last)).strftime("%Y-%m"):
        blockers.append(f"Los meses se cierran en orden: el siguiente por cerrar es {_label(_next_month(_parse(last)).strftime('%Y-%m'))}.")
    shifts = db.query(CashShift).filter(CashShift.status == "Abierto", CashShift.opened_at < end).all()
    if shifts:
        blockers.append("Hay turnos de caja abiertos desde ese mes: " + ", ".join(f"{s.register} de {s.user_name}" for s in shifts) + ". Ciérralos primero.")
    pending = db.query(Purchase).filter(Purchase.status == "Pendiente", Purchase.issued_at >= start, Purchase.issued_at < end).all()
    if pending:
        warnings.append(f"{len(pending)} compra(s) pendiente(s) de recibir de ese mes ({', '.join(p.number for p in pending[:5])}"
                        f"{'…' if len(pending) > 5 else ''}). Después del cierre ya no se reciben: se anulan y se registran con fecha de hoy.")
    try:
        from app.salon import Tab
        tabs = db.query(func.count(Tab.id)).filter(Tab.status == "Abierta", Tab.opened_at < end).scalar() or 0
        if tabs:
            warnings.append(f"{tabs} cuenta(s) del salón abiertas desde ese mes. Se pueden cobrar después: su factura llevará la fecha del cobro.")
    except Exception:  # noqa: BLE001  (sin el módulo del salón no hay cuentas que revisar)
        pass
    return {"blockers": blockers, "warnings": warnings}


def _close_out(p: PeriodClose) -> dict:
    return {"period": p.period, "label": _label(p.period), "status": p.status, "closed_at": p.closed_at.isoformat() if p.closed_at else None,
            "closed_by": p.closed_by, "reopened_at": p.reopened_at.isoformat() if p.reopened_at else None, "reopened_by": p.reopened_by or "",
            "reopen_reason": p.reopen_reason or "", "summary": json.loads(p.summary) if p.summary else None}


# ───────────────────────── API ─────────────────────────
@app.get("/api/periods")
def list_periods(db: Session = Depends(get_db), user: User = Depends(require("cierre_periodo", "reportes"))):
    nxt = _next_to_close(db)
    limit = closed_through(db)
    return {"closed_through": limit.isoformat() if limit else None, "next": nxt, "next_label": _label(nxt) if nxt else None,
            "can_reopen": user.role == "Master", "periods": [_close_out(p) for p in db.query(PeriodClose).order_by(PeriodClose.period.desc()).limit(60).all()]}


@app.get("/api/periods/{period}/preview")
def preview_period(period: str, db: Session = Depends(get_db), user: User = Depends(require("cierre_periodo", "reportes"))):
    _parse(period)
    return {"summary": period_summary(db, period), **period_checks(db, period)}


class CloseIn(BaseModel):
    period: str = Field(max_length=7)
    password: str = Field(max_length=200)


@app.post("/api/periods/close")
def close_period(body: CloseIn, db: Session = Depends(get_db), user: User = Depends(require("cierre_periodo"))):
    _parse(body.period)
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(400, "La clave no es correcta")
    row = db.query(PeriodClose).filter(PeriodClose.period == body.period).with_for_update().first()
    checks = period_checks(db, body.period)
    if checks["blockers"]:
        raise HTTPException(400, " ".join(checks["blockers"]))
    summary = period_summary(db, body.period)
    if row is None:
        row = PeriodClose(period=body.period)
        db.add(row)
    row.status, row.closed_at, row.closed_by, row.summary = "Cerrado", now_local(), user.name, json.dumps(summary, ensure_ascii=False)
    s = summary["sales"]
    audit(db, user, "Cerró período", f"{summary['label']} · ventas netas L {s['net_total']:,.2f} · ISV L {s['isv']:,.2f} · {s['invoices']} factura(s)"
          + (f" · avisos: {' '.join(checks['warnings'])}" if checks["warnings"] else ""), "periodo", None)
    db.commit()
    return {**_close_out(row), "warnings": checks["warnings"]}


class ReopenIn(BaseModel):
    password: str = Field(max_length=200)
    reason: str = Field(min_length=5, max_length=255)


@app.post("/api/periods/{period}/reopen")
def reopen_period(period: str, body: ReopenIn, db: Session = Depends(get_db), user: User = Depends(require("cierre_periodo"))):
    if user.role != "Master":
        raise HTTPException(403, "Solo un usuario Master puede reabrir un período cerrado")
    _parse(period)
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(400, "La clave no es correcta")
    if not body.reason.strip():
        raise HTTPException(400, "Escribe el motivo")
    row = db.query(PeriodClose).filter(PeriodClose.period == period).with_for_update().first()
    if row is None or row.status != "Cerrado":
        raise HTTPException(400, f"{_label(period).capitalize()} no está cerrado")
    if period != last_closed(db):
        raise HTTPException(400, f"Solo se reabre el último mes cerrado ({_label(last_closed(db))}); reábrelos en orden, del más nuevo al más viejo")
    row.status, row.reopened_at, row.reopened_by, row.reopen_reason = "Reabierto", now_local(), user.name, body.reason.strip()
    audit(db, user, "Reabrió período", f"{_label(period)} · {body.reason.strip()}", "periodo", None)
    db.commit()
    return _close_out(row)
