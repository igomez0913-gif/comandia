"""La clave de ejemplo (o una clave débil) nunca debe llegar a un cliente: sin COMANDIA_SECRET propia, Comandia no arranca."""
import os
import subprocess
import sys
import tempfile

import pytest

from app import main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUENA = "a1b2c3d4e5f60718293a4b5c6d7e8f90" * 2


@pytest.mark.parametrize("clave", ["", main.DEFAULT_SECRET, "x" + main.DEFAULT_SECRET + "y" * 40, "corta", "a" * 64, "abababab" * 8])
def test_claves_que_no_sirven(clave):
    assert main.secret_problem(clave)
    with pytest.raises(RuntimeError):
        main.check_secret(clave, dev=False)


def test_modo_desarrollo_solo_avisa(capsys):
    main.check_secret(main.DEFAULT_SECRET, dev=True)  # no lanza
    assert "modo de desarrollo" in capsys.readouterr().out


def test_clave_buena():
    assert main.secret_problem(BUENA) == ""
    main.check_secret(BUENA, dev=False)


def test_la_bateria_no_usa_la_clave_de_ejemplo():
    assert main.SECRET != main.DEFAULT_SECRET and main.secret_problem(main.SECRET) == ""


def _arrancar(env_extra):
    """Arranca la aplicación en otro proceso (como lo haría uvicorn) y devuelve (código de salida, salida)."""
    tmp = tempfile.mkdtemp(prefix="comandia-clave-")
    env = {k: v for k, v in os.environ.items() if k not in ("COMANDIA_SECRET", "COMANDIA_DEV", "TEST_DATABASE_URL")}
    env.update({"DATABASE_URL": f"sqlite:///{tmp}/c.db", "COMANDIA_BACKUP_SCHEDULER": "0", "COMANDIA_LOGS": f"{tmp}/logs",
                "COMANDIA_MARCA": f"{tmp}/marca", "COMANDIA_DEMO": "comercio"})
    env.update(env_extra)
    code = ("from fastapi.testclient import TestClient\nfrom app.main import app\n"
            "with TestClient(app) as c:\n    print('ARRANCO', c.get('/api/health').status_code)\n")
    p = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    return p.returncode, p.stdout + p.stderr


def test_sin_clave_no_arranca():
    rc, out = _arrancar({})
    assert rc != 0 and "ARRANCO" not in out and "COMANDIA NO SE INICIA" in out


def test_con_la_clave_de_ejemplo_no_arranca():
    rc, out = _arrancar({"COMANDIA_SECRET": main.DEFAULT_SECRET})
    assert rc != 0 and "ARRANCO" not in out


def test_con_clave_propia_arranca():
    rc, out = _arrancar({"COMANDIA_SECRET": BUENA})
    assert rc == 0 and "ARRANCO 200" in out, out


def test_desarrollo_arranca_con_aviso():
    rc, out = _arrancar({"COMANDIA_DEV": "1"})
    assert rc == 0 and "ARRANCO 200" in out and "modo de desarrollo" in out, out
