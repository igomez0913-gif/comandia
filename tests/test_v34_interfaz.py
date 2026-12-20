"""v1.1: revisiones de la interfaz que no necesitan navegador (las pruebas con Chromium están en test_ui_humo.py)."""
import os
import re

from app.main import BASE_DIR, PERMISSIONS

STATIC = os.path.join(BASE_DIR, "static")


def test_ningun_nombre_global_se_repite_entre_scripts():
    """Los scripts comparten el ámbito global: un «const» repetido en dos archivos hace que el segundo no cargue en absoluto."""
    seen, dups = {}, []
    for name in sorted(os.listdir(STATIC)):
        if not name.endswith(".js") or name == "sw.js":
            continue
        text = open(os.path.join(STATIC, name), encoding="utf-8").read()
        for m in re.finditer(r"^(?:async\s+)?(?:const|let|function|class)\s+([A-Za-z_$][\w$]*)", text, re.M):
            if m.group(1) in seen and seen[m.group(1)] != name:
                dups.append(f"{m.group(1)} ({seen[m.group(1)]} y {name})")
            seen.setdefault(m.group(1), name)
    assert dups == []


def test_permisos_del_menu_existen_y_servicio_esta_cargado():
    html = open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
    perms = {p for attr in re.findall(r'data-perm(?:-all)?="([^"]+)"', html) for p in attr.split()}
    assert perms - set(PERMISSIONS) == set()
    assert '/static/servicio.js' in html and 'data-view="servicio"' in html and 'id="clock"' in html


def test_los_modulos_de_servicio_vienen_en_todos_los_planes():
    """Decisión del dueño (20/12/2026): reservas, domicilio, espera, agotados, promociones, asistencia y cierre de mes no dependen de la licencia."""
    for name in ("servicio.py", "carta.py", "asistencia.py", "periodos.py"):
        assert "ensure_module" not in open(os.path.join(BASE_DIR, "app", name), encoding="utf-8").read(), name
