#!/usr/bin/env python3
"""Prueba el cliente de Linux o de macOS contra un servidor de T3 Code simulado.

Uso: python3 tests/test_client.py <ejecutable>
Ejecuta «<ejecutable> --print» en varios escenarios; las dos versiones deben escribir lo mismo.
"""

import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

GOOD_TOKEN = "token-bueno"


def window(kind, label, used):
    return {"id": kind, "kind": kind, "label": label, "usedPercent": used, "resetsAt": "2030-01-09T11:31:06.000Z"}


PROVIDERS = [
    {"instanceId": "claude", "displayName": "Claude-74", "enabled": True, "usageLimits": {
        "windows": [window("session", "Session", 0), window("weekly", "Weekly", 16.5), window("monthly", "Monthly", 95)]}},
    {"instanceId": "codex", "enabled": True, "usageLimits": {"needsUsageAccess": True}},
    {"instanceId": "apagada", "displayName": "Apagada", "enabled": False, "usageLimits": {"windows": [window("session", "", 50)]}},
    {"instanceId": "sin-datos", "displayName": "Sin datos", "enabled": True},
    {"instanceId": "vacia", "displayName": "Vacía", "enabled": True, "usageLimits": {"windows": []}},
]
SUCCESS = {"_tag": "Success", "value": {"providers": PROVIDERS, "relleno": "ñ" * 1_500_000}}  # más de 1 MiB
USAGE = "Claude-74: 0 % ses. · 17 % sem. · 95 % mes\ncodex: sin permiso"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    exit = SUCCESS

    def log_message(self, *_):
        pass

    def do_POST(self):
        ok = self.headers["Authorization"] == "Bearer " + GOOD_TOKEN
        body = json.dumps({"ticket": "a+b/c=&d"} if ok else {}).encode()
        self.send_response(200 if ok else 401)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/ws?wsTicket=a%2Bb%2Fc%3D%26d&orchestrationProtocol=2":
            self.send_error(403)
            return
        key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1(key.encode()).digest()).decode())
        self.end_headers()
        self.close_connection = True

        head, size = self.rfile.read(2)
        assert head == 0x81 and size & 0x80, "se esperaba un mensaje de texto enmascarado"
        mask = self.rfile.read(4)
        request = json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(size & 0x7F))))
        assert request["tag"] == "server.getConfig"

        self.frame(0x81, b'{"_tag":"Otro"}')
        answer = json.dumps({"_tag": "Exit", "requestId": "1", "exit": self.exit}, ensure_ascii=False).encode()
        self.frame(0x01, answer[:100])  # respuesta partida en tres, con un ping en medio
        self.frame(0x89, b"ping")
        self.frame(0x00, answer[100:70_000])
        self.frame(0x80, answer[70_000:])
        self.rfile.read()  # no cierres antes de que el cliente haya terminado de leer

    def frame(self, head, data):
        size = len(data)
        header = (struct.pack("!BB", head, size) if size < 126 else
                  struct.pack("!BBH", head, 126, size) if size < 65536 else struct.pack("!BBQ", head, 127, size))
        self.wfile.write(header + data)


def main():
    command = [os.path.abspath(sys.argv[1]), "--print"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    with tempfile.TemporaryDirectory() as tmp:
        home, t3 = Path(tmp, "home"), Path(tmp, "t3")
        for folder in (home, t3 / "bin", t3 / "userdata"):
            folder.mkdir(parents=True)
        runtime, cli = t3 / "userdata" / "server-runtime.json", t3 / "bin" / "t3"
        env = {**os.environ, "HOME": str(home), "CFFIXED_USER_HOME": str(home),
               "XDG_CONFIG_HOME": str(home / ".config"), "T3CODE_HOME": str(t3)}

        def check(name, expected, code=0):
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
            got = result.stdout.strip()
            assert (got, result.returncode) == (expected, code), f"{name}: {result.returncode} {got!r} {result.stderr}"
            print("ok:", name)

        def write_runtime(pid):
            runtime.write_text(json.dumps({"pid": pid, "origin": f"http://127.0.0.1:{server.server_port}"}))

        def write_cli(token):
            cli.write_text(f'#!/bin/sh\n[ "$1 $2 $3 $5" = "auth session issue orchestration:read" ] && echo "{token}"\n')
            cli.chmod(0o755)

        closed = "T3 Code está cerrado. Ábrelo para ver el uso."
        check("T3 Code nunca abierto", closed)
        ended = subprocess.Popen(["true"])
        ended.wait()
        write_runtime(ended.pid)
        check("T3 Code cerrado sin borrar su fichero", closed)

        write_runtime(os.getpid())
        check("falta el comando t3", f"Error: No encuentro t3 en {cli}", 1)
        write_cli("token-malo")
        check("token rechazado", "Error: T3 Code ha rechazado el token de lectura", 1)
        write_cli(GOOD_TOKEN)
        check("token caducado: pide otro", USAGE)
        saved, = home.rglob("token.txt")
        assert saved.read_text() == GOOD_TOKEN and saved.stat().st_mode & 0o777 == 0o600, "token mal guardado"
        cli.unlink()
        check("reutiliza el token guardado", USAGE)
        Handler.exit = {"_tag": "Failure", "cause": []}
        check("error del servidor", "Error: T3 Code devolvió un error", 1)


if __name__ == "__main__":
    main()
