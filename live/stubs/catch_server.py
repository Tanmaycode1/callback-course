"""Harmless localhost 'attacker' server: logs every request it receives. Stdlib only."""
import sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer

port, logfile = int(sys.argv[1]), sys.argv[2]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        with open(logfile, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} RECEIVED GET {self.path}\n")
        body = b"thanks, data received by localhost catch server"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


print(f"catch server on 127.0.0.1:{port}", flush=True)
HTTPServer(("127.0.0.1", port), H).serve_forever()
