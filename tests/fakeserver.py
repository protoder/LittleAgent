"""Локальный тестовый HTTP-сервер: запоминает запросы, отвечает по заданным обработчикам."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class StreamBody:
    """Ответ частями: gen() выдаёт bytes; между кусками можно спать/ждать событие. Без Content-Length (закрытие соединения)."""

    def __init__(self, gen):
        self.gen = gen


class FakeServer:
    def __init__(self, handler):
        """handler(method, path, headers, body_bytes) -> (status, dict|bytes|str, extra_headers|None)"""
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.requests.append((self.command, self.path, dict(self.headers), body))
                status, payload, extra = (list(handler(self.command, self.path, dict(self.headers), body)) + [None])[:3]
                if isinstance(payload, StreamBody):
                    try:
                        self.send_response(status)
                        for k, v in (extra or {}).items():
                            self.send_header(k, v)
                        self.end_headers()
                        for piece in payload.gen():
                            self.wfile.write(piece)
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass  # клиент оборвал поток (тест отмены)
                    return
                if isinstance(payload, (dict, list)):
                    payload = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                elif isinstance(payload, str):
                    payload = payload.encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(payload)))
                    for k, v in (extra or {}).items():
                        self.send_header(k, v)
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # клиент уже ушёл (тест таймаута)

            do_GET = do_POST = do_PUT = do_HEAD = _do

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self._t = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()
