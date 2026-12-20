"""Comandia · la carta del día: platillos agotados («86»), porciones que quedan y promociones por horario (happy hour).

- Agotado: la cocina o la gerencia marca un platillo como agotado, o le pone las porciones que quedan hoy. El salón no puede pedir
  lo agotado, y al enviar a cocina se descuentan las porciones: cuando llegan a 0 el platillo queda agotado solo.
- Promociones: un porcentaje de rebaja para un platillo o un departamento entero, ciertos días de la semana y en un horario
  (por ejemplo, bebidas a −20 % de lunes a jueves de 5 a 7 PM). Se aplica al pedir: el precio de la línea ya lleva la rebaja y su
  nombre dice la promoción en la comanda y en la cuenta. La factura sale con el precio ya rebajado (el precio que pagó el cliente).

Se carga al final de app/main.py, después de app/salon.py."""
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, Date, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Session, relationship

from app.main import SELLABLE_KINDS, Base, Department, Product, User, app, audit, current_user, get_db, now_local, require

WEEKDAYS = "1234567"  # lunes = 1 … domingo = 7
DAY_NAMES = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


# ───────────────────────── Agotados y porciones ─────────────────────────
def is_sold_out(p: Product) -> bool:
    return bool(p.sold_out) or (p.portions_left is not None and Decimal(str(p.portions_left)) <= 0)


def check_available(p: Product, qty: float):
    """Corta si el platillo está agotado o no quedan las porciones que se piden (al tomar el pedido)."""
    if is_sold_out(p):
        raise HTTPException(400, f"«{p.name}» está agotado")
    if p.portions_left is not None and Decimal(str(qty)) > Decimal(str(p.portions_left)):
        raise HTTPException(400, f"De «{p.name}» solo quedan {float(p.portions_left):g} porción(es)")


def consume_portions(db: Session, lines: list):
    """Al enviar a cocina se descuentan las porciones de lo que tiene límite. Se bloquea el producto para que dos meseros
    no se lleven la misma última porción."""
    need: dict = {}
    for ln in lines:
        need[ln.product_id] = need.get(ln.product_id, Decimal("0")) + Decimal(str(ln.qty))
    for pid in sorted(need):
        p = db.query(Product).filter(Product.id == pid).with_for_update().first()
        if p is None:
            continue
        if p.sold_out:
            raise HTTPException(400, f"«{p.name}» se agotó mientras tomabas el pedido. Quítalo o cámbialo antes de enviar.")
        if p.portions_left is None:
            continue
        left = Decimal(str(p.portions_left))
        if need[pid] > left:
            raise HTTPException(400, f"De «{p.name}» solo quedan {float(left):g} porción(es) y el pedido lleva {float(need[pid]):g}")
        p.portions_left = left - need[pid]


class AvailabilityIn(BaseModel):
    sold_out: bool = False
    portions_left: Optional[float] = Field(default=None, ge=0, le=100000)  # vacío = sin límite


def _menu_item(p: Product) -> dict:
    return {"id": p.id, "sku": p.sku, "name": p.name, "kind": p.kind or "producto", "department_id": p.department_id, "station": p.station or "",
            "sold_out": is_sold_out(p), "portions_left": float(p.portions_left) if p.portions_left is not None else None}


@app.get("/api/menu/availability")
def menu_availability(only_limited: bool = False, db: Session = Depends(get_db), user: User = Depends(require("mesas", "cocina", "catalogo"))):
    """Lo que se vende en el salón con su estado: agotado y porciones que quedan (para pintarlo en la pantalla del mesero)."""
    q = db.query(Product).filter(Product.kind.in_(SELLABLE_KINDS))
    if only_limited:
        q = q.filter((Product.sold_out == 1) | (Product.portions_left.isnot(None)))
    return [_menu_item(p) for p in q.order_by(Product.name).limit(2000).all()]


@app.put("/api/products/{pid}/availability")
def set_availability(pid: int, body: AvailabilityIn, db: Session = Depends(get_db), user: User = Depends(require("cocina", "catalogo"))):
    p = db.query(Product).filter(Product.id == pid).with_for_update().first()
    if not p:
        raise HTTPException(404, "Producto no encontrado")
    if (p.kind or "producto") not in SELLABLE_KINDS:
        raise HTTPException(400, f"«{p.name}» no se vende en el salón")
    before = "agotado" if is_sold_out(p) else (f"{float(p.portions_left):g} porciones" if p.portions_left is not None else "disponible")
    p.sold_out = 1 if body.sold_out else 0
    p.portions_left = Decimal(str(body.portions_left)) if body.portions_left is not None else None
    after = "agotado" if is_sold_out(p) else (f"{body.portions_left:g} porciones" if body.portions_left is not None else "disponible")
    audit(db, user, "Cambió disponibilidad", f"{p.name}: {before} → {after}", "producto", p.id)
    db.commit()
    return _menu_item(p)


@app.post("/api/menu/availability/reset")
def reset_availability(db: Session = Depends(get_db), user: User = Depends(require("cocina", "catalogo"))):
    """Nuevo día: todo vuelve a estar disponible y sin límite de porciones."""
    n = db.query(Product).filter((Product.sold_out == 1) | (Product.portions_left.isnot(None))).update(
        {Product.sold_out: 0, Product.portions_left: None}, synchronize_session=False)
    audit(db, user, "Reactivó la carta", f"{n} platillo(s) vuelven a estar disponibles", "producto", None)
    db.commit()
    return {"ok": True, "count": n}


# ───────────────────────── Promociones por horario ─────────────────────────
class Promotion(Base):
    __tablename__ = "promotions"
    id = Column(Integer, primary_key=True)
    name = Column(String(60), nullable=False)
    percent = Column(Numeric(5, 2), nullable=False)  # rebaja: 20 = −20 %
    product_id = Column(Integer, ForeignKey("products.id"), nullable=True)  # un platillo…
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)  # …o todo un departamento (bebidas, postres)
    days = Column(String(7), default=WEEKDAYS)  # días de la semana en que aplica: «1234» = lunes a jueves
    start_time = Column(String(5), default="00:00")  # «17:00»; si termina antes de empezar, cruza la medianoche (22:00 a 02:00)
    end_time = Column(String(5), default="23:59")
    date_from = Column(Date, nullable=True)
    date_to = Column(Date, nullable=True)
    active = Column(Integer, default=1)
    product = relationship("Product")
    department = relationship("Department")


def _hm(value: str) -> time:
    try:
        h, m = value.split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        raise HTTPException(400, "La hora se escribe como HH:MM, por ejemplo 17:30")


def _applies_at(pr: Promotion, when: datetime) -> bool:
    if not pr.active:
        return False
    if pr.date_from and when.date() < pr.date_from or pr.date_to and when.date() > pr.date_to:
        return False
    start, end, now = _hm(pr.start_time), _hm(pr.end_time), when.time().replace(second=0, microsecond=0)
    day = when.isoweekday()
    if start <= end:
        return str(day) in (pr.days or "") and start <= now <= end
    # cruza la medianoche: de 22:00 a 02:00 del día siguiente; la madrugada cuenta como parte del día anterior
    if now >= start:
        return str(day) in (pr.days or "")
    return now <= end and str(7 if day == 1 else day - 1) in (pr.days or "")


def active_promotion(db: Session, product: Product, when: Optional[datetime] = None) -> Optional[Promotion]:
    """La promoción que aplica ahora a este platillo (la de mayor rebaja si hay varias). La del platillo gana a la del departamento al empatar."""
    when = when or now_local()
    found = [pr for pr in db.query(Promotion).filter(Promotion.active == 1).all()
             if (pr.product_id == product.id or (pr.product_id is None and pr.department_id and pr.department_id == product.department_id)) and _applies_at(pr, when)]
    if not found:
        return None
    return max(found, key=lambda pr: (Decimal(str(pr.percent)), pr.product_id is not None))


def apply_promotion(db: Session, product: Product, unit_price: Decimal) -> tuple:
    """(precio con la rebaja, nombre de la promoción o «»)."""
    pr = active_promotion(db, product)
    if pr is None:
        return unit_price, ""
    price = (unit_price * (Decimal("100") - Decimal(str(pr.percent))) / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return price, f"{pr.name} -{float(pr.percent):g}%"  # guion simple: el «−» no existe en la fuente del PDF ni en la impresora térmica


class PromotionIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    percent: float = Field(gt=0, le=100)
    product_id: Optional[int] = None
    department_id: Optional[int] = None
    days: str = Field(default=WEEKDAYS, max_length=7)
    start_time: str = Field(default="00:00", max_length=5)
    end_time: str = Field(default="23:59", max_length=5)
    date_from: Optional[date] = None
    date_to: Optional[date] = None
    active: bool = True


def _promo_out(pr: Promotion, now: Optional[datetime] = None) -> dict:
    return {"id": pr.id, "name": pr.name, "percent": float(pr.percent), "product_id": pr.product_id, "product": pr.product.name if pr.product else "",
            "department_id": pr.department_id, "department": pr.department.name if pr.department else "", "days": pr.days or "",
            "days_label": ", ".join(DAY_NAMES[int(d) - 1] for d in sorted(pr.days or "")), "start_time": pr.start_time, "end_time": pr.end_time,
            "date_from": pr.date_from.isoformat() if pr.date_from else None, "date_to": pr.date_to.isoformat() if pr.date_to else None,
            "active": bool(pr.active), "running": _applies_at(pr, now or now_local())}


def _fill(db: Session, pr: Promotion, body: PromotionIn):
    if bool(body.product_id) == bool(body.department_id):
        raise HTTPException(400, "Elige un platillo o un departamento (uno de los dos)")
    if body.product_id:
        p = db.get(Product, body.product_id)
        if not p or (p.kind or "producto") not in SELLABLE_KINDS:
            raise HTTPException(400, "Producto no válido")
    if body.department_id and not db.get(Department, body.department_id):
        raise HTTPException(400, "Departamento no válido")
    days = "".join(sorted(set(body.days)))
    if not days or any(d not in WEEKDAYS for d in days):
        raise HTTPException(400, "Elige al menos un día de la semana (1 = lunes … 7 = domingo)")
    _hm(body.start_time), _hm(body.end_time)
    if body.date_from and body.date_to and body.date_to < body.date_from:
        raise HTTPException(400, "La fecha final es antes de la inicial")
    pr.name, pr.percent, pr.product_id, pr.department_id = body.name.strip(), Decimal(str(round(body.percent, 2))), body.product_id, body.department_id
    pr.days, pr.start_time, pr.end_time, pr.date_from, pr.date_to, pr.active = days, body.start_time, body.end_time, body.date_from, body.date_to, 1 if body.active else 0


@app.get("/api/promotions")
def list_promotions(db: Session = Depends(get_db), user: User = Depends(current_user)):
    now = now_local()
    return [_promo_out(pr, now) for pr in db.query(Promotion).order_by(Promotion.active.desc(), Promotion.name).all()]


@app.post("/api/promotions")
def create_promotion(body: PromotionIn, db: Session = Depends(get_db), user: User = Depends(require("precios"))):
    pr = Promotion()
    _fill(db, pr, body)
    db.add(pr)
    db.flush()
    audit(db, user, "Creó promoción", f"{pr.name} · −{float(pr.percent):g}% · {pr.start_time}–{pr.end_time}", "promocion", pr.id)
    db.commit()
    return _promo_out(pr)


@app.put("/api/promotions/{prid}")
def update_promotion(prid: int, body: PromotionIn, db: Session = Depends(get_db), user: User = Depends(require("precios"))):
    pr = db.get(Promotion, prid)
    if not pr:
        raise HTTPException(404, "Promoción no encontrada")
    _fill(db, pr, body)
    audit(db, user, "Cambió promoción", f"{pr.name} · −{float(pr.percent):g}% · {pr.start_time}–{pr.end_time} · {'activa' if pr.active else 'pausada'}", "promocion", pr.id)
    db.commit()
    return _promo_out(pr)


@app.delete("/api/promotions/{prid}")
def delete_promotion(prid: int, db: Session = Depends(get_db), user: User = Depends(require("precios"))):
    pr = db.get(Promotion, prid)
    if not pr:
        raise HTTPException(404, "Promoción no encontrada")
    audit(db, user, "Eliminó promoción", pr.name, "promocion", pr.id)
    db.delete(pr)
    db.commit()
    return {"ok": True}
