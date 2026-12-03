from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading


class _KeepAliveHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OK")

    def do_HEAD(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


def start_keepalive_server() -> ThreadingHTTPServer | None:
    port_raw = os.getenv("PORT", "").strip()
    if not port_raw.isdigit():
        return None

    port = int(port_raw)
    server = ThreadingHTTPServer(("0.0.0.0", port), _KeepAliveHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"🌐 Keep-alive server listening on port {port}")
    return server
