#!/usr/bin/env python3
"""releases-serve — HTTPS-раздача каталога релизов через Tailscale Serve.

Спека: docs/specs/releases-hosting.md. Слушает только 127.0.0.1 (наружу —
tailscale serve, TLS на *.ts.net). Только GET/HEAD, без листинга каталогов,
без выхода за корень. Каждый запрос — строка в access.jsonl (кто/когда/что).

Запуск: python3 releases-serve.py --root <dir> [--port 8080]
"""
import argparse
import json
import os
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ACCESS_LOG = os.path.expanduser("~/.local/state/releases-serve/access.jsonl")
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_KEEP_LINES = 5000


def _rotate(path):
    try:
        if os.path.getsize(path) <= LOG_MAX_BYTES:
            return
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()
        keep = lines[-LOG_KEEP_LINES:]
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(keep)
        os.replace(tmp, path)
    except OSError:
        pass


def _log(entry):
    try:
        os.makedirs(os.path.dirname(ACCESS_LOG), mode=0o700, exist_ok=True)
        _rotate(ACCESS_LOG)
        with open(ACCESS_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        os.chmod(ACCESS_LOG, 0o600)
    except OSError:
        pass


class Handler(SimpleHTTPRequestHandler):
    root = None

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=Handler.root, **kw)

    def log_message(self, fmt, *args):  # noqa: A003 — журнал свой, не stderr
        pass

    def _safe(self, path):
        real = os.path.realpath(path)
        root = os.path.realpath(Handler.root)
        return real == root or real.startswith(root + os.sep)

    def do_GET(self):  # noqa: N802
        self._serve(head=False)

    def do_HEAD(self):  # noqa: N802
        self._serve(head=True)

    def _serve(self, head):
        path = self.translate_path(self.path)
        # Только существующий обычный файл внутри корня; иначе 404 (и в журнал).
        if (not self._safe(path) or not os.path.isfile(path)
                or os.path.isdir(path)):
            self.send_error(404)
            _log({"ts": int(time.time()), "ip": self.client_address[0],
                  "method": self.command, "path": self.path, "status": 404,
                  "bytes": 0, "ua": self.headers.get("User-Agent", "")[:200]})
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            self.send_error(404)
            _log({"ts": int(time.time()), "ip": self.client_address[0],
                  "method": self.command, "path": self.path, "status": 404,
                  "bytes": 0, "ua": self.headers.get("User-Agent", "")[:200]})
            return
        if head:
            self.send_response(200)
            self.send_header("Content-Length", str(size))
            self.end_headers()
            status, sent = 200, 0
        else:
            status, sent = 200, size
            super().do_GET()
        _log({"ts": int(time.time()), "ip": self.client_address[0],
              "method": self.command, "path": self.path, "status": status,
              "bytes": sent, "ua": self.headers.get("User-Agent", "")[:200]})

    def do_POST(self):  # noqa: N802
        self.send_error(405)
        _log({"ts": int(time.time()), "ip": self.client_address[0],
              "method": "POST", "path": self.path, "status": 405,
              "bytes": 0, "ua": self.headers.get("User-Agent", "")[:200]})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    Handler.root = os.path.realpath(a.root)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"releases-serve: {a.host}:{a.port} → {Handler.root}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
