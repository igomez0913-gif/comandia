#!/usr/bin/env bash
# Comandia con MySQL. La primera vez pregunta los datos de conexión y los guarda en database.url
cd "$(dirname "$0")"
[ -f database.url ] || python3 comandia_cmd.py setup_mysql || exit 1
export DATABASE_URL="$(head -n1 database.url)"
# Una clave de menos de 32 caracteres no sirve (Comandia no arranca con ella): se genera otra, como en iniciar.bat
[ -f .secret ] && [ "$(head -n1 .secret | tr -d '\r\n' | wc -c)" -lt 32 ] && rm -f .secret
[ -f .secret ] || (umask 077; python3 -c "import secrets;print(secrets.token_hex(32))" > .secret)  # solo la lee el dueño
export COMANDIA_SECRET="$(head -n1 .secret)"
python3 -m uvicorn app.main:app --app-dir . --host 127.0.0.1 --port 8100
