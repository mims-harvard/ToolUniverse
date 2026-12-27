"""Small local web servers, plain and TLS, that say on which connection a request came in."""

import datetime
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def write_certificate(folder, name, host="localhost"):
    """A self-signed certificate for *host*. Returns the paths (certificate, key)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=2))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    certificate_file, key_file = folder / f"{name}.pem", folder / f"{name}.key"
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return str(certificate_file), str(key_file)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def do_GET(self):
        path = self.path
        if path.startswith("http://"):  # asked as a proxy
            path = "/" + path.split("/", 3)[3]
        self.count = getattr(self, "count", 0) + 1
        self.server.seen.append((self.command, path))
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if path == "/drop-always" or (path == "/drop-kept" and self.count > 1):
            self.close_connection = True  # no answer, as a server that timed us out
            return
        if path.startswith("/slow"):
            self.server.release.wait(20)
        headers = {}
        status = 200
        if path.startswith("/redirect"):
            status, headers = 302, {"Location": "/after", "Set-Cookie": "step=1"}
        if path.startswith("/set-cookie"):
            headers = {"Set-Cookie": "user=one; Path=/"}
        body = json.dumps(
            {
                "connection": self.client_address[1],
                "asked": path,
                "method": self.command,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "padding": "x" * (300_000 if path.startswith("/big") else 0),
            }
        ).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_POST = do_HEAD = do_PUT = do_DELETE = do_GET

    def do_CONNECT(self):
        self.server.seen.append((self.command, self.path))
        self.send_error(403)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except OSError:
            self.close_connection = True

    def log_message(self, *args):
        pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def handle_error(self, request, client_address):
        pass


def start_server(certificate=None):
    """A running server with ``url``, ``seen`` (requests) and ``release`` (ends /slow)."""
    server = _Server(("127.0.0.1", 0), _Handler)
    server.seen, server.release = [], threading.Event()
    scheme = "http"
    if certificate:
        scheme = "https"
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*certificate)
        server.socket = context.wrap_socket(
            server.socket, server_side=True, do_handshake_on_connect=False
        )
    server.url = f"{scheme}://localhost:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop_server(server):
    server.release.set()
    server.shutdown()
    server.server_close()


def wait_until(condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "waited in vain"
        time.sleep(0.01)
