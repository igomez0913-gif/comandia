# Comandia — gestión para restaurantes, cafés y bares (v1.0.0)

Salón con plano de mesas, cuentas y pedidos, comandas por estación (impresora de red y pantalla de cocina), recetas con costo por ingredientes,
inventario, caja y turnos, y facturación SAR de Honduras (CAI, ISV, libros). Funciona sin internet, en un solo equipo o como servidor para varias computadoras.

Usuario de demostración: `luis@miempresa.hn` · clave `comandia123` (cámbiala con el botón **Clave**). Una base nueva arranca con un restaurante de ejemplo
(menú con recetas, descriptivos y dos salones); se limpia en **Configuración › Instalar en un cliente nuevo**.

## Cómo iniciarlo

**Windows, versión portátil (la más fácil):** descomprime `comandia-portatil-<versión>.zip` en `C:\Comandia` y haz doble clic en **`Comandia.exe`**.
Trae su propio Python: no hay que instalar nada ni tener internet. Solo hace falta MySQL 8 o MariaDB; la primera vez te pregunta sus datos.
`crear-acceso-directo.bat` pone los iconos en el escritorio. Se apaga con el icono **Detener Comandia**, `detener.bat` o `Comandia.exe /detener`.

**Windows, versión normal (con Python 3.11 o más nuevo):** descomprime `comandia-<versión>.zip` en `C:\Comandia` y abre `Comandia.exe` (o `iniciar.bat`).
La primera vez instala las librerías (requiere internet).

**Linux/Mac:** `pip install -r requirements.txt` y `./iniciar.sh`.

**Puertos:** en un solo equipo Comandia usa `http://127.0.0.1:8100` (Vértice usa el 8000), así que los dos pueden estar abiertos a la vez; cada uno con su carpeta, su base de datos y su `.secret`.
En modo servidor usa el 443 (HTTPS) y el 80 (instalación); si ese equipo ya tiene otro sistema en esos puertos, edita `servidor.conf` (`puerto_https=8443`, `puerto_http=8080`) **antes** de ejecutar `servidor\instalar-servidor.bat`.

Los datos viven en MySQL/MariaDB (SQLite solo para pruebas). Comandia trabaja con aislamiento `READ COMMITTED` (un doble clic en «Cobrar» no emite dos facturas): si activas el registro binario, usa `binlog_format=MIXED` o `ROW`, nunca `STATEMENT`. Guarda copia de `.secret` y de la base: son lo único que no se puede regenerar.
Respaldos diarios automáticos en **Configuración › Respaldos**; herramientas: `python comandia_cmd.py <herramienta>` (`setup_mysql`, `actualizar_db`, `resumen_db`, `restaurar`, `servidor`).

Varias computadoras en la red (HTTPS propio, inicio automático): **[servidor/GUIA-SERVIDOR.md](servidor/GUIA-SERVIDOR.md)**.

## Primer día en un restaurante

1. **Configuración › Datos del emisor:** nombre, RTN, dirección y logo. Activa **«Los precios incluyen el ISV»** (el precio del menú es lo que paga el cliente).
2. **Configuración:** carga el CAI que autoriza el SAR y crea usuarios (Mesero, Cajero, Cocina…).
3. **Restaurante › Plano de salones:** dibuja tus salones y mesas (arrastra, gira, nombra). **Impresoras:** la IP de cada estación (cocina, barra…) y *Imprimir prueba*.
4. **Inventario:** crea tus productos con su tipo: *platillo* (se vende, con receta), *insumo* (ingrediente), *elaborado* (se prepara) o *producto* (se compra y se vende tal cual).
   **Restaurante › Recetas:** arma cada receta; el costo y el margen salen solos. **Descriptivos:** «sin cebolla», «término medio», «extra queso» (con recargo opcional).
5. Compras de insumos en **Proveedores / Reabastecer**, y **Conteo físico** para ajustar el inventario.

## Cómo se trabaja

- **Salón** (mesero): toca una mesa → abre cuenta → elige platillos (con descriptivos y notas) → **Enviar a cocina** → la comanda sale en la impresora de la estación y aparece en su pantalla.
  Puede cambiar de mesa, unir cuentas, pasar consumos y dividir por comensal. Anular algo ya enviado pide motivo y el PIN de un supervisor.
  **Dividir la cuenta:** cambiar de comensal un consumo (aun enviado a cocina), partir un plato compartido entre varios comensales (la cocina lo ve una sola vez),
  o dividir toda la cuenta en partes iguales. Los centavos se reparten sin perder ni inventar nada: la suma de las partes es siempre el total.
  Cada parte se factura con su fracción exacta (cantidad × precio = importe, y la nota de crédito puede devolver justo lo cobrado) y el inventario baja en proporción.
  «Juntar» devuelve cada consumo al comensal que lo pidió. Si un comensal ya pagó su parte de un plato compartido, lo que falta se puede cobrar o anular (se fueron sin pagar), pero ya no juntar ni pasar de mesa.
  Un solo consumo de más de ~L 1,000,000 no se divide (el sistema avisa); la existencia se guarda con 4 decimales y las facturas con 8.
- **Cocina y barra:** pantalla con *Nuevos / En preparación / Listos*, aviso sonoro y tiempos con color. Al mesero le avisa cuando algo está listo.
- **Caja:** cobra toda la cuenta, por comensal o por consumos; propina sugerida, pago dividido y cambio. Emite la factura SAR, descuenta los ingredientes y cierra la cuenta en una sola operación.
  Abre y cierra **turnos de caja** con cuadre por forma de pago (las propinas entran a lo esperado).
- **Gerencia:** reportes y libros SAR, **productos anulados**, rentabilidad, cuentas por pagar, bancos y bitácora de auditoría.
- **Servicio** (pantalla nueva):
  - **Para llevar y a domicilio:** se crean desde el salón o desde Servicio con cliente, teléfono, dirección y hora prometida; la comanda sale marcada PARA LLEVAR o A DOMICILIO.
    El tablero sigue la entrega (pendiente → listo → en camino → entregado), avisa de lo atrasado y de lo entregado sin cobrar (pago contra entrega).
  - **Reservas:** a nombre de quién, cuántos, cuándo y en qué mesas; no deja dos reservas en la misma mesa a horas que se cruzan. El plano del salón avisa de la próxima reserva
    y **Sentar** abre la cuenta con su nombre y comensales.
  - **Lista de espera:** en orden de llegada, con el tiempo prometido y la espera promedio del día; **Sentar** abre la cuenta.
  - **Agotados («86») y porciones:** la cocina marca lo que se acabó o cuántas porciones quedan; el salón no lo puede pedir y cada envío a cocina descuenta porciones.
  - **Promociones por horario (happy hour):** rebaja por platillo o departamento, ciertos días y horas (también de noche, cruzando la medianoche); se aplica sola al pedir.
  - **Asistencia:** cada usuario marca entrada y salida con el botón **Asistencia** de la barra superior; la gerencia ve las horas por persona y cierra jornadas olvidadas.
  - **Cierre de mes:** congela el mes con su resumen (ventas, ISV, cobros, propinas, compras). Desde entonces no se anula ninguna factura, nota ni compra de ese mes
    (se corrige con un documento de hoy). Se cierra en orden; solo un **Master** reabre el último mes, con clave y motivo.

| Rol | Qué hace |
|---|---|
| **Master / Administrador** | Todo (el Master además administra a otros Master). |
| **Mesero** | Abre cuentas, pide, envía, cambia/une mesas. No cobra ni ve costos; anular lo enviado necesita PIN. |
| **Cajero** | Cobra, abre y cierra su turno. |
| **Cocina** | Solo su pantalla de comandas. |
| **Contador** | Reportes, libros SAR, compras, bancos, costos y cierre de mes. |
| Supervisor, Bodeguero | Gerente de turno (aprueba con PIN) y almacén. |

Los permisos se aplican en el servidor, no solo ocultando botones. Se editan en `ROLE_DEFS` (`app/main.py`).

## Impresoras de comandas y de caja

Térmicas de red por **IP** (ESC/POS, puerto 9100). Solo se aceptan direcciones de la red local. La impresora de **Caja** imprime el **ticket de pago al cobrar** (mismo formato del ticket de la pantalla, con CAI, ISV y pagos); sin ella, o si no responde, el ticket se imprime desde el navegador. El botón *Ticket* de Ventas también usa la de caja. La factura tamaño carta sigue en Ventas › Imprimir. Si una impresora falla, el pedido sale igual: la comanda queda en la pantalla de cocina y se puede **reimprimir**.
Probado con una impresora simulada; al instalar, usa **Imprimir prueba** y revisa el corte y los acentos en tu modelo.

## Licencias

Planes Básico, Profesional, Empresarial y Todo con claves firmadas (ECDSA) ligadas al código de instalación; prueba de 30 días; funciona sin internet.
Los módulos de servicio (reservas, lista de espera, para llevar y domicilio, agotados, promociones, asistencia y cierre de mes) vienen en todos los planes, también en el Básico.
Lo que nunca se bloquea: facturar, los reportes del SAR, el respaldo manual y el acceso a los datos. Guía: [herramientas/GUIA-LICENCIAS.md](herramientas/GUIA-LICENCIAS.md).
**La llave privada de firma no va en el repositorio** (`herramientas/llaves/`, ignorada por git): quien la tenga emite licencias.

## Seguridad

Claves con PBKDF2, sesiones JWT con versión de clave, bloqueo de intentos por correo y equipo, cierre por inactividad, cifrado de claves guardadas (SMTP),
cabeceras y CSP estrictas, llaves de API de solo lectura, y bitácora que no se puede editar. **Clave propia (`COMANDIA_SECRET`):** firma las sesiones y cifra la clave del correo. `Comandia.exe`, `iniciar.bat`, `iniciar.sh` y el servidor la generan en `.secret` (64 caracteres al azar) y la cargan solos. Sin ella, con la clave de ejemplo o con menos de 32 caracteres **Comandia no arranca** y explica qué falta; solo `COMANDIA_DEV=1` lo deja pasar con un aviso, para desarrollar en un equipo propio (nunca en un cliente). Si cambias la clave se cierran las sesiones y hay que volver a escribir la clave del correo.
Otras variables útiles: `DATABASE_URL`, `COMANDIA_TZ_OFFSET` (por defecto `-6`, Honduras), `COMANDIA_CORS`, `COMANDIA_DOCS=1`.
La licencia sin internet no es infalible: sube el costo de evadirla, no lo elimina.

## Pruebas y empaquetado

```bash
pip install -r requirements-dev.txt
python -m pytest                       # SQLite temporal; TEST_DATABASE_URL=mysql+pymysql://… para MariaDB
windows/build.sh                       # Comandia.exe (MinGW-w64)
windows/build-portable.sh              # dist/comandia-portatil-<versión>.zip
windows/build-normal.sh                # dist/comandia-<versión>.zip
```

Las pruebas de interfaz usan Playwright y Chromium (se omiten solas si no están). Los `.bat` deben ir con saltos de línea CRLF y las herramientas se lanzan con `comandia_cmd.py` (no con `python -m`) para que sirvan también compiladas.

## Estado

Hecho: salón, cuentas, comandas, cocina, recetas, descriptivos, preparación, caja con propinas, SAR, servidor, respaldos y empaquetado;
reservas, lista de espera, para llevar y domicilio, agotados y porciones, promociones por horario, asistencia y cierre de mes.
Pendiente: la compilación protegida con Nuitka (`compilar/`, se ejecuta en Windows); pedidos en línea o por QR e integración con apps de delivery.
