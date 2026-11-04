#!/bin/sh

./core/openplc &

sleep 3

python - <<'PY'
import socket
import time

for _ in range(10):
    try:
        s = socket.create_connection(("127.0.0.1", 43628), timeout=2)
        s.sendall(b"start_modbus(1502)\n")
        s.close()
        print("OpenPLC Modbus server start command sent")
        break
    except Exception as e:
        print("Waiting for OpenPLC interactive server...", e)
        time.sleep(1)
PY

python -c "from ui_server import app; app.run(host='0.0.0.0', port=5001, debug=False)"
