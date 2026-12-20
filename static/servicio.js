/* Comandia · servicio: pedidos para llevar y a domicilio, reservas, lista de espera, agotados, promociones por horario,
   asistencia del personal y cierre de mes. Cada pestaña se muestra solo a quien tiene el permiso (el servidor lo vuelve a revisar). */

const servState = { tab: "pedidos", day: "" };
const SERV_TABS = [
  ["pedidos", "Para llevar y domicilio", ["mesas", "cobrar"]], ["reservas", "Reservas", ["mesas", "cobrar"]], ["espera", "Lista de espera", ["mesas", "cobrar"]],
  ["agotados", "Agotados", ["cocina", "catalogo"]], ["promos", "Promociones", ["precios", "mesas", "cobrar"]],
  ["asistencia", "Asistencia", ["usuarios", "reportes"]], ["cierre", "Cierre de mes", ["cierre_periodo", "reportes"]],
];
const DELIVERY_LABEL = { pendiente: "Pendiente", listo: "Listo", en_camino: "En camino", entregado: "Entregado" };
const KIND_LABEL = { llevar: "Para llevar", domicilio: "A domicilio" };
const svHora = (iso) => (iso ? new Date(iso).toLocaleTimeString("es-HN", { hour: "2-digit", minute: "2-digit" }) : "");
const pad2 = (n) => String(n).padStart(2, "0");
/** «AAAA-MM-DDTHH:MM» en la hora del equipo, para los campos de fecha y hora. */
const localInput = (d) => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
const todayIso = () => localInput(new Date()).slice(0, 10);

async function renderService(root) {
  const tabs = SERV_TABS.filter(([, , perms]) => can(...perms));
  if (!tabs.length) { root.innerHTML = `<div class="card"><p>No tienes permiso para esta pantalla.</p></div>`; return; }
  if (!tabs.find((t) => t[0] === servState.tab)) servState.tab = tabs[0][0];
  root.innerHTML = `<div class="section-head"><h2>Servicio</h2></div>
    <div class="salon-tabs">${tabs.map(([k, label]) => `<button class="tab-chip ${k === servState.tab ? "on" : ""}" data-st="${k}">${label}</button>`).join("")}</div><div id="serv-body"></div>`;
  $$("[data-st]", root).forEach((b) => b.onclick = () => { servState.tab = b.dataset.st; render(); });
  const body = $("#serv-body");
  await ({ pedidos: renderOrders, reservas: renderReservations, espera: renderWaitlist, agotados: renderSoldOut, promos: renderPromos,
    asistencia: renderAttendance, cierre: renderPeriods }[servState.tab])(body);
}

/** Abre una cuenta en el salón (para tomar el pedido o cobrar). */
function openInSalon(tabId) {
  if (typeof SALON !== "undefined") SALON.tab = { id: tabId };
  goto("salon");
}

/* ───────── para llevar y domicilio ───────── */
function orderModal(kind) {
  const soon = new Date(Date.now() + (kind === "domicilio" ? 45 : 20) * 60000);
  openModal(kind === "domicilio" ? "Pedido a domicilio" : "Pedido para llevar", [
    { name: "name", label: "Cliente", placeholder: "Nombre de quien pide" },
    { name: "phone", label: "Teléfono", placeholder: "9999-9999" },
    ...(kind === "domicilio" ? [{ name: "address", label: "Dirección de entrega", required: true, full: true, placeholder: "Colonia, calle, casa y una referencia" }] : []),
    { name: "promised_at", label: kind === "domicilio" ? "Entregar a las" : "Pasa a recoger a las", type: "datetime-local", value: localInput(soon) },
    { name: "notes", label: "Notas", full: true, placeholder: "Ej. paga con L 500" },
  ], async (b) => {
    const t = await api("/api/tabs", { method: "POST", body: { kind, name: b.name, phone: b.phone, address: b.address || "", promised_at: b.promised_at || null, notes: b.notes } });
    closeModal(); toast(`Pedido ${t.number} creado: agrega los productos`); openInSalon(t.id); return "stay";
  }, { submitLabel: "Crear y tomar el pedido" });
}

async function renderOrders(root) {
  const board = await api("/api/orders");
  const row = (t) => {
    const flow = t.kind === "domicilio" ? ["pendiente", "listo", "en_camino", "entregado"] : ["pendiente", "listo", "entregado"];
    const next = flow[flow.indexOf(t.delivery_status) + 1];
    return `<tr class="${t.late ? "late" : ""}"><td><strong>${esc(t.number)}</strong><br><small>${KIND_LABEL[t.kind]}</small></td>
      <td>${esc(t.name || "")}<br><small>${esc(t.phone || "")}</small>${t.kind === "domicilio" ? `<br><small>${esc(t.address)}</small>` : ""}</td>
      <td>${t.promised_at ? svHora(t.promised_at) : "—"}${t.late ? ` ${pill("Atrasado")}` : ""}</td><td>${money(t.total)}<br><small>${t.status === "Abierta" ? "Por cobrar" : "Cobrado"}</small></td>
      <td>${pill(DELIVERY_LABEL[t.delivery_status] || t.delivery_status)}${t.courier ? `<br><small>${esc(t.courier)}</small>` : ""}</td>
      <td class="actions">${t.status === "Abierta" && can("mesas") ? `<button class="btn sm" data-open="${t.id}">Abrir</button>` : ""}
        ${next ? `<button class="btn sm primary" data-next="${t.id}" data-to="${next}" data-kind="${t.kind}">${DELIVERY_LABEL[next]}</button>` : ""}</td></tr>`;
  };
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Pedidos por entregar</h3><div class="actions">
      ${can("mesas") ? `<button class="btn" id="o-llevar">Para llevar</button><button class="btn primary" id="o-dom">A domicilio</button>` : ""}<button class="btn ghost" id="o-ref">Actualizar</button></div></div>
    ${table(["Pedido", "Cliente", "Hora", "Total", "Entrega", ""], board.pending.map(row), "No hay pedidos pendientes")}</div>
    <div class="card"><h3>Entregados hoy</h3>${board.unpaid_delivered ? `<p class="warn-note">${board.unpaid_delivered} pedido(s) entregados todavía por cobrar.</p>` : ""}
    ${table(["Pedido", "Cliente", "Hora", "Total", "Entrega", ""], board.delivered.map(row), "Nada entregado hoy")}</div>`;
  if ($("#o-llevar")) $("#o-llevar").onclick = () => orderModal("llevar");
  if ($("#o-dom")) $("#o-dom").onclick = () => orderModal("domicilio");
  $("#o-ref").onclick = () => render();
  $$("[data-open]", root).forEach((b) => b.onclick = () => openInSalon(+b.dataset.open));
  $$("[data-next]", root).forEach((b) => b.onclick = () => {
    const id = +b.dataset.next, to = b.dataset.to;
    if (to === "en_camino") {
      return openModal("Despachar pedido", [{ name: "courier", label: "Repartidor", required: true }],
        (v) => run(() => api(`/api/tabs/${id}/delivery`, { method: "PUT", body: { status: to, courier: v.courier } }), "Pedido en camino").then(() => closeModal()), { submitLabel: "Despachar" });
    }
    run(() => api(`/api/tabs/${id}/delivery`, { method: "PUT", body: { status: to } }), `Pedido ${DELIVERY_LABEL[to].toLowerCase()}`);
  });
  const tick = setInterval(() => { if (!$("#modal").classList.contains("open") && !document.hidden && view === "servicio" && servState.tab === "pedidos") render(); }, 30000);
  if (typeof onLeave === "function") onLeave(() => clearInterval(tick));
}

/* ───────── reservas ───────── */
async function tablesList() {
  const salons = await api("/api/salons");
  return salons.flatMap((s) => s.items.filter((i) => i.kind === "mesa").map((i) => ({ id: i.id, label: `${s.name} · Mesa ${i.name} (${i.seats})`, free: !i.tab })));
}
function tablePicker(all, selected = []) {
  return `<div class="full"><span>Mesas</span><div class="check-grid">${all.map((t) => `<label class="check"><input type="checkbox" name="t_${t.id}" ${selected.includes(t.id) ? "checked" : ""} /> ${esc(t.label)}</label>`).join("") || `<span class="muted">No hay mesas en el plano</span>`}</div></div>`;
}
const pickedTables = (form) => $$("input[type=checkbox][name^=t_]", form).filter((c) => c.checked).map((c) => +c.name.slice(2));

async function reservationModal(r = null) {
  const all = await tablesList();
  const start = r ? r.starts_at.slice(0, 16) : localInput(new Date(Date.now() + 2 * 3600000));
  openForm(r ? `Reserva ${r.number}` : "Nueva reserva", [
    { name: "name", label: "A nombre de", required: true, value: r ? r.name : "" }, { name: "phone", label: "Teléfono", value: r ? r.phone : "" },
    { name: "guests", label: "Personas", type: "number", min: 1, max: 200, value: r ? r.guests : 2, required: true },
    { name: "starts_at", label: "Fecha y hora", type: "datetime-local", value: start, required: true },
    { name: "minutes", label: "Aparta las mesas (minutos)", type: "number", min: 15, max: 720, step: 15, value: r ? r.minutes : 120 },
    { name: "notes", label: "Notas", full: true, value: r ? r.notes : "", placeholder: "Cumpleaños, silla para bebé…" },
  ].map(fieldHtml).join("") + tablePicker(all, r ? r.tables.map((t) => t.id) : []), async (form) => {
    const v = Object.fromEntries(new FormData(form).entries());
    const body = { name: v.name, phone: v.phone, guests: +v.guests, starts_at: v.starts_at, minutes: +v.minutes || 120, notes: v.notes, table_ids: pickedTables(form) };
    const saved = await api(r ? `/api/reservations/${r.id}` : "/api/reservations", { method: r ? "PUT" : "POST", body });
    (saved.warnings || []).forEach((w) => toast(w));
    toast(r ? "Reserva actualizada" : `Reserva ${saved.number} registrada`);
    await render();
  }, { wide: true });
}

async function renderReservations(root) {
  servState.day = servState.day || todayIso();
  const list = await api(`/api/reservations?day=${servState.day}`);
  const rows = list.map((r) => `<tr class="${r.late ? "late" : ""}"><td><strong>${svHora(r.starts_at)}</strong> – ${svHora(r.ends_at)}</td>
    <td>${esc(r.name)}<br><small>${esc(r.phone)}</small></td><td>${r.guests}</td><td>${esc(r.tables.map((t) => t.name).join(", ") || "Sin mesa")}</td>
    <td>${pill(r.status)}${r.late ? " " + pill("Atrasada") : ""}${r.notes ? `<br><small>${esc(r.notes)}</small>` : ""}</td>
    <td class="actions">${["Pendiente", "Confirmada"].includes(r.status) && can("mesas") ? `<button class="btn sm primary" data-seat="${r.id}">Sentar</button>
      ${r.status === "Pendiente" ? `<button class="btn sm" data-rs="${r.id}" data-s="Confirmada">Confirmar</button>` : ""}
      <button class="btn sm" data-edit="${r.id}">Cambiar</button><button class="btn sm" data-rs="${r.id}" data-s="No llegó">No llegó</button>
      <button class="btn sm danger" data-rs="${r.id}" data-s="Cancelada">Cancelar</button>` : r.tab_id && can("mesas") ? `<button class="btn sm" data-tab="${r.tab_id}">Ver cuenta</button>` : ""}</td></tr>`);
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Reservas</h3><div class="actions"><input type="date" id="r-day" value="${servState.day}" />
      ${can("mesas") ? `<button class="btn primary" id="r-new">Nueva reserva</button>` : ""}</div></div>
    ${table(["Hora", "Cliente", "Personas", "Mesas", "Estado", ""], rows, "No hay reservas para este día")}</div>`;
  $("#r-day").onchange = (e) => { servState.day = e.target.value || todayIso(); render(); };
  if ($("#r-new")) $("#r-new").onclick = () => reservationModal();
  $$("[data-edit]", root).forEach((b) => b.onclick = () => reservationModal(list.find((r) => r.id === +b.dataset.edit)));
  $$("[data-tab]", root).forEach((b) => b.onclick = () => openInSalon(+b.dataset.tab));
  $$("[data-rs]", root).forEach((b) => b.onclick = async () => {
    const s = b.dataset.s;
    if (s === "Cancelada" && !(await askConfirm("¿Cancelar la reserva? La mesa queda libre para otros.", "Cancelar reserva", true))) return;
    run(() => api(`/api/reservations/${b.dataset.rs}/status`, { method: "POST", body: { status: s } }), `Reserva: ${s.toLowerCase()}`);
  });
  $$("[data-seat]", root).forEach((b) => b.onclick = async () => {
    const r = list.find((x) => x.id === +b.dataset.seat);
    const all = (await tablesList()).filter((t) => t.free);
    openForm(`Sentar a ${r.name}`, `<p class="full muted">Elige dónde se sienta. Si no marcas ninguna, se usan las mesas de la reserva (${esc(r.tables.map((t) => t.name).join(", ") || "ninguna")}).</p>` + tablePicker(all),
      async (form) => { const out = await api(`/api/reservations/${r.id}/seat`, { method: "POST", body: { table_ids: pickedTables(form) } }); closeModal(); toast(`Cuenta ${out.tab.number} abierta`); openInSalon(out.tab.id); return "stay"; },
      { submitLabel: "Sentar y abrir la cuenta", wide: true });
  });
}

/* ───────── lista de espera ───────── */
async function renderWaitlist(root) {
  const wl = await api("/api/waitlist");
  const rows = wl.waiting.map((w) => `<tr class="${w.over_quote ? "late" : ""}"><td>${w.position}</td><td>${esc(w.name)}<br><small>${esc(w.phone)}</small></td><td>${w.guests}</td>
    <td>${fmtMin(w.waited_minutes)}${w.quoted_minutes ? ` <small>de ${w.quoted_minutes} min</small>` : ""}</td><td>${esc(w.notes)}</td>
    <td class="actions">${can("mesas") ? `<button class="btn sm primary" data-seat="${w.id}">Sentar</button><button class="btn sm" data-gone="${w.id}">Se fue</button>` : ""}</td></tr>`);
  const done = wl.done.map((w) => `<tr><td>${esc(w.name)}</td><td>${w.guests}</td><td>${pill(w.status)}</td><td>${fmtMin(w.waited_minutes)}</td></tr>`);
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Esperando mesa</h3><div class="actions">${wl.average_wait_minutes != null ? `<span class="muted">Espera promedio hoy: ${fmtMin(wl.average_wait_minutes)}</span>` : ""}
      ${can("mesas") ? `<button class="btn primary" id="w-new">Anotar</button>` : ""}</div></div>
    ${table(["#", "Cliente", "Personas", "Espera", "Notas", ""], rows, "Nadie está esperando")}</div>
    <div class="card"><h3>Hoy</h3>${table(["Cliente", "Personas", "Resultado", "Esperó"], done, "Todavía nada")}</div>`;
  if ($("#w-new")) $("#w-new").onclick = () => openModal("Anotar en lista de espera", [
    { name: "name", label: "Nombre", required: true }, { name: "phone", label: "Teléfono" }, { name: "guests", label: "Personas", type: "number", min: 1, value: 2, required: true },
    { name: "quoted_minutes", label: "Tiempo que se le dijo (min)", type: "number", min: 0, value: wl.average_wait_minutes || 15 }, { name: "notes", label: "Notas", full: true },
  ], (v) => api("/api/waitlist", { method: "POST", body: { name: v.name, phone: v.phone, guests: +v.guests, quoted_minutes: +v.quoted_minutes || 0, notes: v.notes } }).then((w) => { toast(`${w.name}: lugar ${w.position} en la lista`); return render(); }));
  $$("[data-gone]", root).forEach((b) => b.onclick = () => run(() => api(`/api/waitlist/${b.dataset.gone}/status`, { method: "POST", body: { status: "Se fue" } }), "Sacado de la lista"));
  $$("[data-seat]", root).forEach((b) => b.onclick = async () => {
    const w = wl.waiting.find((x) => x.id === +b.dataset.seat);
    const free = (await tablesList()).filter((t) => t.free);
    openForm(`Sentar a ${w.name}`, tablePicker(free), async (form) => {
      const out = await api(`/api/waitlist/${w.id}/seat`, { method: "POST", body: { table_ids: pickedTables(form) } }); closeModal(); toast(`Cuenta ${out.tab.number} abierta`); openInSalon(out.tab.id); return "stay";
    }, { submitLabel: "Sentar y abrir la cuenta", wide: true });
  });
}

/* ───────── agotados ───────── */
async function renderSoldOut(root) {
  const items = await api("/api/menu/availability");
  const rows = items.map((p) => `<tr class="${p.sold_out ? "late" : ""}"><td>${esc(p.name)}<br><small>${esc(p.sku)}</small></td><td>${esc(p.station || "")}</td>
    <td>${p.sold_out ? pill("Agotado") : p.portions_left != null ? `Quedan ${p.portions_left}` : "Disponible"}</td>
    <td class="actions"><button class="btn sm ${p.sold_out ? "" : "danger"}" data-86="${p.id}" data-on="${p.sold_out ? 0 : 1}">${p.sold_out ? "Ya hay" : "Agotado"}</button>
      <button class="btn sm" data-portions="${p.id}">Porciones</button></td></tr>`);
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Lo que se acabó hoy</h3><div class="actions"><input id="so-q" placeholder="Buscar…" />
      <button class="btn" id="so-reset">Nuevo día: todo disponible</button></div></div>
    <p class="muted small">Un platillo agotado no se puede pedir en el salón. Con porciones, cada envío a cocina las descuenta y al llegar a 0 queda agotado solo.</p>
    ${table(["Platillo", "Estación", "Estado", ""], rows, "No hay productos de venta")}</div>`;
  $("#so-q").oninput = (e) => { const q = e.target.value.toLowerCase(); $$("tbody tr", root).forEach((tr) => tr.classList.toggle("hidden", !tr.textContent.toLowerCase().includes(q))); };
  $("#so-reset").onclick = async () => { if (await askConfirm("¿Marcar toda la carta como disponible y quitar los límites de porciones?", "Sí, todo disponible")) run(() => api("/api/menu/availability/reset", { method: "POST" }), "Carta disponible"); };
  $$("[data-86]", root).forEach((b) => b.onclick = () => run(() => api(`/api/products/${b.dataset["86"]}/availability`, { method: "PUT", body: { sold_out: b.dataset.on === "1" } })));
  $$("[data-portions]", root).forEach((b) => b.onclick = () => {
    const p = items.find((x) => x.id === +b.dataset.portions);
    openModal(`Porciones de ${p.name}`, [{ name: "n", label: "Porciones que quedan hoy (vacío = sin límite)", type: "number", min: 0, step: "any", value: p.portions_left ?? "" }],
      (v) => run(() => api(`/api/products/${p.id}/availability`, { method: "PUT", body: { sold_out: false, portions_left: v.n === "" ? null : +v.n } }), "Porciones guardadas").then(() => closeModal()));
  });
}

/* ───────── promociones por horario ───────── */
const DAY_OPTS = [["1", "Lun"], ["2", "Mar"], ["3", "Mié"], ["4", "Jue"], ["5", "Vie"], ["6", "Sáb"], ["7", "Dom"]];
async function promoModal(p = null) {
  const [products, deps] = await Promise.all([api("/api/products"), api("/api/departments")]);
  const sellable = products.filter((x) => x.sellable);
  const target = p ? (p.product_id ? `p${p.product_id}` : `d${p.department_id}`) : "";
  const opts = [...deps.departments.map((d) => ({ value: `d${d.id}`, label: `Departamento: ${d.name}` })), ...sellable.map((x) => ({ value: `p${x.id}`, label: x.name }))];
  openForm(p ? `Promoción ${p.name}` : "Nueva promoción", [
    { name: "name", label: "Nombre", required: true, value: p ? p.name : "Happy hour" }, { name: "percent", label: "Rebaja (%)", type: "number", min: 1, max: 100, step: "any", required: true, value: p ? p.percent : 20 },
    { name: "target", label: "Aplica a", type: "select", options: opts, value: target, full: true },
    { name: "start_time", label: "Desde", type: "time", value: p ? p.start_time : "17:00", required: true }, { name: "end_time", label: "Hasta", type: "time", value: p ? p.end_time : "19:00", required: true },
    { name: "date_from", label: "Desde el día (opcional)", type: "date", value: p && p.date_from ? p.date_from : "" }, { name: "date_to", label: "Hasta el día (opcional)", type: "date", value: p && p.date_to ? p.date_to : "" },
  ].map(fieldHtml).join("") + `<div class="full"><span>Días</span><div class="check-grid">${DAY_OPTS.map(([d, l]) => `<label class="check"><input type="checkbox" name="d_${d}" ${!p || p.days.includes(d) ? "checked" : ""} /> ${l}</label>`).join("")}</div></div>
    <label class="full check"><input type="checkbox" name="active" ${!p || p.active ? "checked" : ""} /> Activa</label>`, async (form) => {
    const v = Object.fromEntries(new FormData(form).entries());
    const days = DAY_OPTS.map(([d]) => d).filter((d) => form.elements[`d_${d}`].checked).join("");
    const body = { name: v.name, percent: +v.percent, product_id: v.target.startsWith("p") ? +v.target.slice(1) : null, department_id: v.target.startsWith("d") ? +v.target.slice(1) : null,
      days, start_time: v.start_time, end_time: v.end_time, date_from: v.date_from || null, date_to: v.date_to || null, active: form.elements.active.checked };
    await api(p ? `/api/promotions/${p.id}` : "/api/promotions", { method: p ? "PUT" : "POST", body });
    toast("Promoción guardada"); await render();
  }, { wide: true });
}
async function renderPromos(root) {
  const list = await api("/api/promotions");
  const edit = can("precios");
  const rows = list.map((p) => `<tr><td><strong>${esc(p.name)}</strong></td><td>−${p.percent}%</td><td>${esc(p.product || "Departamento " + p.department)}</td>
    <td>${esc(p.days_label)} · ${esc(p.start_time)}–${esc(p.end_time)}${p.date_from || p.date_to ? `<br><small>${dateOnly(p.date_from)} a ${dateOnly(p.date_to)}</small>` : ""}</td>
    <td>${p.running ? pill("En curso") : p.active ? pill("Activa") : pill("Pausada")}</td>
    <td class="actions">${edit ? `<button class="btn sm" data-edit="${p.id}">Cambiar</button><button class="btn sm danger" data-del="${p.id}">Eliminar</button>` : ""}</td></tr>`);
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Promociones por horario</h3>${edit ? `<button class="btn primary" id="p-new">Nueva promoción</button>` : ""}</div>
    <p class="muted small">La rebaja se aplica sola al pedir en el salón dentro del horario; la línea dice el nombre de la promoción. Si dos aplican, gana la mayor.</p>
    ${table(["Nombre", "Rebaja", "Aplica a", "Cuándo", "Estado", ""], rows, "No hay promociones")}</div>`;
  if ($("#p-new")) $("#p-new").onclick = () => promoModal();
  $$("[data-edit]", root).forEach((b) => b.onclick = () => promoModal(list.find((p) => p.id === +b.dataset.edit)));
  $$("[data-del]", root).forEach((b) => b.onclick = async () => { if (await askConfirm("¿Eliminar la promoción?", "Eliminar", true)) run(() => api(`/api/promotions/${b.dataset.del}`, { method: "DELETE" }), "Promoción eliminada"); });
}

/* ───────── asistencia ───────── */
async function clockModal() {
  const me = await api("/api/attendance/me");
  const open = me.open;
  openForm(open ? "Marcar salida" : "Marcar entrada",
    `<p class="full">${open ? `Entraste a las <strong>${svHora(open.clock_in)}</strong> (${fmtMin(open.minutes)}).` : "No has marcado tu entrada."} Hoy llevas ${fmtMin(me.today_minutes)}.</p>`
    + fieldHtml({ name: "note", label: "Nota (opcional)", full: true }),
    async (form) => {
      const r = await api("/api/attendance/clock", { method: "POST", body: { action: open ? "salida" : "entrada", note: form.elements.note.value } });
      toast(open ? `Salida marcada: ${r.hours} h` : `Entrada marcada a las ${svHora(r.clock_in)}`);
    }, { submitLabel: open ? "Marcar salida" : "Marcar entrada" });
}
async function renderAttendance(root) {
  const end = servState.attEnd || todayIso(), start = servState.attStart || localInput(new Date(Date.now() - 6 * 86400000)).slice(0, 10);
  const rep = await api(`/api/attendance?start=${start}&end=${end}`);
  const people = rep.people.map((p) => `<tr class="${p.check ? "late" : ""}"><td>${esc(p.user_name)}</td><td>${p.days}</td><td><strong>${p.hours}</strong> h</td><td>${p.open ? "Trabajando" : ""}${p.check ? " " + pill("Revisar") : ""}</td></tr>`);
  const rows = rep.rows.map((r) => `<tr class="${r.check ? "late" : ""}"><td>${esc(r.user_name)}</td><td>${fullDate(r.clock_in)}</td><td>${r.clock_out ? fullDate(r.clock_out) : "—"}</td><td>${r.hours} h</td>
    <td>${esc(r.note)}${r.fixed_by ? `<br><small>Cerró ${esc(r.fixed_by)}</small>` : ""}</td><td>${r.open && can("usuarios") ? `<button class="btn sm" data-fix="${r.id}">Cerrar jornada</button>` : ""}</td></tr>`);
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Horas trabajadas</h3><div class="actions"><input type="date" id="a-start" value="${start}" /><input type="date" id="a-end" value="${end}" /></div></div>
    ${table(["Persona", "Días", "Horas", ""], people, "Nadie marcó en estas fechas")}</div>
    <div class="card"><h3>Entradas y salidas</h3>${table(["Persona", "Entrada", "Salida", "Horas", "Nota", ""], rows)}</div>`;
  $("#a-start").onchange = (e) => { servState.attStart = e.target.value; render(); };
  $("#a-end").onchange = (e) => { servState.attEnd = e.target.value; render(); };
  $$("[data-fix]", root).forEach((b) => b.onclick = () => openModal("Cerrar jornada olvidada", [
    { name: "clock_out", label: "Hora real de salida", type: "datetime-local", required: true, value: localInput(new Date()) },
    { name: "note", label: "Motivo", required: true, full: true, placeholder: "Olvidó marcar la salida" },
  ], (v) => run(() => api(`/api/attendance/${b.dataset.fix}/close`, { method: "POST", body: v }), "Jornada cerrada").then(() => closeModal())));
}

/* ───────── cierre de mes ───────── */
async function renderPeriods(root) {
  const info = await api("/api/periods");
  const target = servState.period || info.next;
  const prev = target ? await api(`/api/periods/${target}/preview`).catch(() => null) : null;
  const s = prev && prev.summary;
  const rows = info.periods.map((p) => `<tr><td>${esc(p.label)}</td><td>${pill(p.status)}</td><td>${p.closed_at ? fullDate(p.closed_at) + " · " + esc(p.closed_by) : ""}</td>
    <td>${p.summary ? money(p.summary.sales.net_total) : ""}</td><td>${p.reopened_at ? `${esc(p.reopened_by)}: ${esc(p.reopen_reason)}` : ""}</td>
    <td>${info.can_reopen && p.status === "Cerrado" ? `<button class="btn sm danger" data-reopen="${p.period}">Reabrir</button>` : ""}</td></tr>`);
  root.innerHTML = `<div class="card"><div class="section-head"><h3>Cierre de mes</h3><div class="actions"><input type="month" id="pc-month" value="${target || ""}" /></div></div>
    <p class="muted small">${info.closed_through ? `Cerrado hasta el ${dateOnly(info.closed_through)}.` : "Todavía no se ha cerrado ningún mes."} Después de cerrar no se anula ninguna factura, nota ni compra de ese mes: se corrige con un documento de hoy.</p>
    ${s ? `<div class="profit-kpis"><div><small>Ventas netas</small><strong>${money(s.sales.net_total)}</strong></div><div><small>ISV</small><strong>${money(s.sales.isv)}</strong></div>
      <div><small>Facturas</small><strong>${s.sales.invoices}</strong></div><div><small>Notas de crédito</small><strong>${money(s.sales.credit_notes_total)}</strong></div>
      <div><small>Cobros</small><strong>${money(s.payments_total)}</strong></div><div><small>Propinas</small><strong>${money(s.tips_total)}</strong></div>
      <div><small>Compras</small><strong>${money(s.purchases.total)}</strong></div></div>
      ${prev.blockers.map((b) => `<p class="warn-note">${esc(b)}</p>`).join("")}${prev.warnings.map((w) => `<p class="muted">${esc(w)}</p>`).join("")}
      ${can("cierre_periodo") && !prev.blockers.length ? `<button class="btn primary" id="pc-close">Cerrar ${esc(s.label)}</button>` : ""}` : `<p class="muted">El mes en curso se cierra a partir del día 1 del siguiente.</p>`}</div>
    <div class="card"><h3>Meses cerrados</h3>${table(["Mes", "Estado", "Cerrado", "Ventas netas", "Reapertura", ""], rows, "Ninguno")}</div>`;
  $("#pc-month").onchange = (e) => { servState.period = e.target.value; render(); };
  if ($("#pc-close")) $("#pc-close").onclick = () => openModal(`Cerrar ${s.label}`, [
    { type: "info", html: `<p>Después de cerrar no se podrá anular nada de ${esc(s.label)}. Escribe tu clave para confirmar.</p>` },
    { name: "password", label: "Tu clave", type: "password", required: true, autocomplete: "current-password" },
  ], (v) => api("/api/periods/close", { method: "POST", body: { period: target, password: v.password } }).then((r) => { (r.warnings || []).forEach((w) => toast(w)); toast(`${s.label} cerrado`); servState.period = ""; return render(); }), { submitLabel: "Cerrar el mes", danger: true });
  $$("[data-reopen]", root).forEach((b) => b.onclick = () => openModal("Reabrir mes", [
    { name: "reason", label: "Motivo", required: true, full: true }, { name: "password", label: "Tu clave", type: "password", required: true, autocomplete: "current-password" },
  ], (v) => api(`/api/periods/${b.dataset.reopen}/reopen`, { method: "POST", body: v }).then(() => { toast("Mes reabierto"); return render(); }), { submitLabel: "Reabrir", danger: true }));
}
