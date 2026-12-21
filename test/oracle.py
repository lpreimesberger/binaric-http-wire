#!/usr/bin/env python3
"""Oracle tests for binaric-http-wire.

Runs entirely inside a temporary project copy/store so the repository's
.binaric/ store and dist/ are never touched. Invokes `binaric` from PATH.
"""

import gzip
import http.server
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BINARIC = shutil.which("binaric") or "binaric"

FAILURES = []
CHECKS = 0


def fail(msg):
    FAILURES.append(msg)
    print("FAIL:", msg)


def ok(msg):
    global CHECKS
    CHECKS += 1


def parse_bool(s):
    if s == "true":
        return True
    if s == "false":
        return False
    raise ValueError(f"not a bool: {s!r}")


def parse_bytes_line(s):
    m = re.fullmatch(r'#x"([0-9a-fA-F]*)"', s)
    if not m:
        raise ValueError(f"not a bytes line: {s!r}")
    return bytes.fromhex(m.group(1))


def split_out(out):
    lines = out.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def fmt_arg(a):
    if isinstance(a, bytes):
        return "0x" + a.hex()
    if isinstance(a, bool):
        return "true" if a else "false"
    return str(a)


def run_cmd(cmd, cwd=None, timeout=60):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


# ---------------------------------------------------------------------------
# Pure test table
# ---------------------------------------------------------------------------

REASONS = {
    100: "Continue",
    101: "Switching Protocols",
    200: "OK",
    201: "Created",
    204: "No Content",
    206: "Partial Content",
    301: "Moved Permanently",
    302: "Found",
    304: "Not Modified",
    307: "Temporary Redirect",
    308: "Permanent Redirect",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    408: "Request Timeout",
    409: "Conflict",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
    504: "Gateway Timeout",
}


def expected_format_request(method, host, target, extra_headers, body):
    out = f"{method} {target} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n".encode()
    eb = extra_headers.encode()
    if eb:
        if not eb.endswith(b"\r\n"):
            eb += b"\r\n"
        out += eb
    if len(body) > 0 or method not in ("GET", "HEAD"):
        out += f"Content-Length: {len(body)}\r\n".encode()
    out += b"\r\n" + body
    return out


def expected_format_response(status, reason, content_type, extra_headers, body):
    if reason == "":
        reason = REASONS.get(status, "")
    out = f"HTTP/1.1 {status} {reason}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n".encode()
    eb = extra_headers.encode()
    if eb:
        if not eb.endswith(b"\r\n"):
            eb += b"\r\n"
        out += eb
    out += b"\r\n" + body
    return out


def build_pure_cases():
    cases = []

    def add(root, args, expected):
        if not isinstance(expected, list):
            expected = [expected]
        cases.append((root, args, expected))

    # ---- http_parse_req_line ----
    req_valid = [
        (b"GET / HTTP/1.1\r\n\r\n", "GET", "/", "HTTP/1.1"),
        (b"POST /a/b?x=1 HTTP/1.0\r\nHost: x\r\n\r\n", "POST", "/a/b?x=1", "HTTP/1.0"),
        (b"PUT /x HTTP/1.9\r\n", "PUT", "/x", "HTTP/1.9"),
        (b"DELETE /x HTTP/1.1", "DELETE", "/x", "HTTP/1.1"),
        (b"OPTIONS * HTTP/1.1\r\n", "OPTIONS", "*", "HTTP/1.1"),
        (b"PATCH /a HTTP/1.1\r\n", "PATCH", "/a", "HTTP/1.1"),
        (b"get /lower HTTP/1.1\r\n", "get", "/lower", "HTTP/1.1"),
        (b"HEAD /very/long/path?with=many&params=1 HTTP/1.1\r\n", "HEAD", "/very/long/path?with=many&params=1", "HTTP/1.1"),
    ]
    for raw, m, t, v in req_valid:
        add("http_parse_req_line", [raw], [True, m, t, v])

    req_invalid = [
        b"",
        b"\r\n",
        b"GET\r\n",
        b"GET /\r\n",
        b"GET / HTTP/1.1 extra\r\n",
        b" GET / HTTP/1.1\r\n",
        b"GET / HTTP/1.1 \r\n",
        b"GET  / HTTP/1.1\r\n",
        b"GET  HTTP/1.1\r\n",
        b" /  HTTP/1.1\r\n",
        b"GET / HTTP/2.0\r\n",
        b"get / http/1.1\r\n",
        b"GET / HTTP/1\r\n",
        b"GET / HTTP/1.1\t\r\n",
        b"GET\t/\tHTTP/1.1\r\n",
        b"GET /\x00 HTTP/1.1\r\n",
        b"GET /\x01 HTTP/1.1\r\n",
        b"GET /\x1f HTTP/1.1\r\n",
        b"GET /\xff HTTP/1.1\r\n",
        b"GET / HTTP/1.1\xc3\x28\r\n",
    ]
    for raw in req_invalid:
        add("http_parse_req_line", [raw], [False, "", "", ""])

    # ---- http_parse_resp_line ----
    resp_valid = [
        (b"HTTP/1.1 200 OK\r\n", "HTTP/1.1", 200, "OK"),
        (b"HTTP/1.0 404 Not Found\r\nX: y\r\n\r\n", "HTTP/1.0", 404, "Not Found"),
        (b"HTTP/1.1 204\r\n", "HTTP/1.1", 204, ""),
        (b"HTTP/1.1 200 \r\n", "HTTP/1.1", 200, ""),
        (b"HTTP/1.1 101 Switching Protocols\r\n", "HTTP/1.1", 101, "Switching Protocols"),
        (b"HTTP/1.1 599 Custom Reason Here\r\n", "HTTP/1.1", 599, "Custom Reason Here"),
        (b"HTTP/1.1 500 Internal Server Error", "HTTP/1.1", 500, "Internal Server Error"),
        (b"HTTP/1.0 304 Not Modified\r\nCache-Control: x\r\n\r\n", "HTTP/1.0", 304, "Not Modified"),
        (b"HTTP/1.1 100 Continue\r\n", "HTTP/1.1", 100, "Continue"),
        (b"HTTP/1.1 206 Partial Content\r\n", "HTTP/1.1", 206, "Partial Content"),
    ]
    for raw, v, s, r in resp_valid:
        add("http_parse_resp_line", [raw], [True, v, s, r])

    resp_invalid = [
        b"",
        b"\r\n",
        b"HTTP/1.1\r\n",
        b"HTTP/1.1 \r\n",
        b"HTTP/1.1 20 OK\r\n",
        b"HTTP/1.1 2000 OK\r\n",
        b"HTTP/1.1 099 Low\r\n",
        b"HTTP/1.1 600 High\r\n",
        b"HTTP/2.0 200 OK\r\n",
        b"HTTP/1.2 200 OK\r\n",
        b"http/1.1 200 OK\r\n",
        b"HTTP/1.1  200 OK\r\n",
        b"HTTP/1.1 ABC OK\r\n",
        b"HTTP/1.1 2O0 OK\r\n",
        b"HTTP/1.1 200\tOK\r\n",
        b"HTTP/1.1 -20 OK\r\n",
        b"HTTP/1.1 +20 OK\r\n",
        b"HTTP/1.1 1.0 OK\r\n",
        b"HTTP/1.1 200 \xff\r\n",
        b"\xff / HTTP/1.1 200 OK\r\n",
        b"HTTP/1.1 200 \x01bad\r\n",
    ]
    for raw in resp_invalid:
        add("http_parse_resp_line", [raw], [False, "", 0, ""])

    # ---- http_header_get ----
    head_raw = (
        b"GET / HTTP/1.1\r\n"
        b"Host: example.com\r\n"
        b"Content-Type: text/plain\r\n"
        b"X-Dup: first\r\n"
        b"X-Dup: second\r\n"
        b"X-Empty:   \r\n"
        b"X-OWS: \t value \t \r\n"
        b"X-Colon: a:b:c\r\n"
        b"X-NoSpace:value\r\n"
        b"\r\nBODY"
    )
    head_cases = [
        (head_raw, "host", [True, "example.com"]),
        (head_raw, "HOST", [True, "example.com"]),
        (head_raw, "hOsT", [True, "example.com"]),
        (head_raw, "content-type", [True, "text/plain"]),
        (head_raw, "CONTENT-TYPE", [True, "text/plain"]),
        (head_raw, "x-dup", [True, "first"]),
        (head_raw, "X-DUP", [True, "first"]),
        (head_raw, "x-empty", [True, ""]),
        (head_raw, "x-ows", [True, "value"]),
        (head_raw, "x-colon", [True, "a:b:c"]),
        (head_raw, "x-nospace", [True, "value"]),
        (head_raw, "x-missing", [False, ""]),
        (head_raw, "", [False, ""]),
        (head_raw, "Host ", [False, ""]),
        (b"Host: x\r\nX-Test: \t v \t\r\n", "host", [True, "x"]),
        (b"Host: x\r\nX-Test: \t v \t\r\n", "x-test", [True, "v"]),
        (b"Host: x\r\nX-Test: \t v \t\r\n", "nope", [False, ""]),
        (b"GET / HTTP/1.1\r\nBadLine\r\nHost: x\r\n\r\n", "host", [False, ""]),
        (b"GET / HTTP/1.1\r\nHost: x\r\nBadLine\r\n\r\n", "host", [True, "x"]),
        (b"GET / HTTP/1.1\r\n: nope\r\nX: y\r\n\r\n", "x", [False, ""]),
        (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello", "content-length", [True, "5"]),
        (b"GET / HTTP/1.1\r\nX: \xff\r\n\r\n", "x", [False, ""]),
        (b"GET / HTTP/1.1\r\n\r\n", "host", [False, ""]),
        (b"GET / HTTP/1.1\r\nX-Empty: \r\n\r\n", "x-empty", [True, ""]),
    ]
    for raw, name, expected in head_cases:
        add("http_header_get", [raw, name], expected)

    # ---- http_body_offset ----
    body_cases = [
        (b"GET / HTTP/1.1\r\nHost: a\r\n\r\nBODY", [True, 27]),
        (b"GET / HTTP/1.1\r\n\r\n", [True, 18]),
        (b"\r\n\r\n", [True, 4]),
        (b"A\r\n\r\nB\r\n\r\n", [True, 5]),
        (b"GET / HTTP/1.1\r\nHost: a", [False, 0]),
        (b"", [False, 0]),
        (b"\r\n", [False, 0]),
        (b"\r\n\r", [False, 0]),
    ]
    for raw, expected in body_cases:
        add("http_body_offset", [raw], expected)

    # ---- http_format_request ----
    body = b"hi"
    fmt_req_cases = [
        ("GET", "example.com", "/", "", b""),
        ("GET", "example.com:8080", "/path?q=1", "", b""),
        ("GET", "example.com", "/", "", body),
        ("HEAD", "example.com", "/", "", b""),
        ("HEAD", "example.com", "/", "", body),
        ("POST", "example.com", "/submit", "", b""),
        ("POST", "example.com", "/submit", "", body),
        ("PUT", "example.com", "/x", "", b""),
        ("DELETE", "example.com", "/x", "", b""),
        ("PATCH", "ex", "/x", "X-A: 1", b"abc"),
        ("GET", "ex", "/", "X-A: 1", b""),
        ("GET", "ex", "/", "X-A: 1\r\n", b""),
        ("GET", "ex", "/", "X-A: 1\r\nX-B: 2\r\n", b""),
        ("POST", "ex", "/", "X-A: 1", b"0123456789"),
    ]
    for method, host, target, extra, b in fmt_req_cases:
        add("http_format_request", [method, host, target, extra, b], expected_format_request(method, host, target, extra, b))

    bigbody = bytes(range(256)) * 4
    add(
        "http_format_request",
        ["POST", "big.example", "/up", "", bigbody],
        expected_format_request("POST", "big.example", "/up", "", bigbody),
    )
    emptystr = bytes()
    add(
        "http_format_request",
        ["GET", "h", "/", "", emptystr],
        expected_format_request("GET", "h", "/", "", emptystr),
    )

    # ---- http_format_response ----
    for status in sorted(REASONS):
        exp = expected_format_response(status, "", "text/plain", "", b"")
        add("http_format_response", [status, "", "text/plain", "", b""], exp)
    fmt_resp_cases = [
        (200, "OK", "text/plain", "", b"hi"),
        (404, "Custom", "text/plain", "", b""),
        (599, "", "text/plain", "", b""),
        (201, "", "application/json", "X-A: 1", b'{"a":1}'),
        (500, "", "text/plain", "X-A: 1\r\n", b"err"),
        (204, "", "text/plain", "X-A: 1\r\nX-B: 2\r\n", b""),
        (302, "", "text/html", "", b"redirect"),
        (503, "", "application/octet-stream", "", bytes(range(64))),
    ]
    for st, rsn, ct, extra, b in fmt_resp_cases:
        add(
            "http_format_response",
            [st, rsn, ct, extra, b],
            expected_format_response(st, rsn, ct, extra, b),
        )

    # ---- http_reason_phrase ----
    for status, phrase in sorted(REASONS.items()):
        add("http_reason_phrase", [status], phrase)
    for status in [0, 199, 209, 300, 418, 505, 999]:
        add("http_reason_phrase", [status], "")

    # ---- http_decode_chunked ----
    def chunked(parts, trailers=b"", last_ext=b""):
        out = b""
        for p in parts:
            out += f"{len(p):x}".encode() + b"\r\n" + p + b"\r\n"
        out += b"0" + last_ext + b"\r\n" + trailers + b"\r\n"
        return out

    add("http_decode_chunked", [b"5\r\nhello\r\n0\r\n\r\n"], [True, b"hello"])
    add("http_decode_chunked", [b"0\r\n\r\n"], [True, b""])
    add("http_decode_chunked", [b"5;foo=bar\r\nhello\r\n0\r\n\r\n"], [True, b"hello"])
    add(
        "http_decode_chunked",
        [b"5\r\nhello\r\n6;ext=1\r\n world\r\n0\r\nX-Trailer: v\r\n\r\n"],
        [True, b"hello world"],
    )
    add(
        "http_decode_chunked",
        [b"0;last=1\r\nX-A: 1\r\nX-B: 2\r\n\r\n"],
        [True, b""],
    )
    add("http_decode_chunked", [b"A\r\n0123456789\r\n0\r\n\r\n"], [True, b"0123456789"])
    add("http_decode_chunked", [b"a\r\n0123456789\r\n0\r\n\r\n"], [True, b"0123456789"])
    add("http_decode_chunked", [b"4\r\na\r\nb\r\n0\r\n\r\n"], [True, b"a\r\nb"])
    add(
        "http_decode_chunked",
        [chunked([b"hello", b" ", b"world"])],
        [True, b"hello world"],
    )
    big_decoded = b"A" * 82000
    big_raw = (f"{len(big_decoded):x}\r\n".encode() + big_decoded + b"\r\n0\r\n\r\n")
    # Pass the large ASCII raw body as a UTF-8 arg (0x-hex would exceed MAX_ARG_STRLEN).
    add("http_decode_chunked", [big_raw.decode("ascii")], [True, big_decoded])
    big_chunks = [big_decoded[i : i + 16384] for i in range(0, len(big_decoded), 16384)]
    big_chunked = chunked(big_chunks)
    add("http_decode_chunked", [big_chunked.decode("ascii")], [True, big_decoded])
    # invalid chunked bodies
    for bad in [
        b"",
        b"0",
        b"0\r\n",
        b"0\r\nX: y\r\n",
        b"ZZ\r\n",
        b";x\r\n",
        b"-1\r\n",
        b"+1\r\n",
        b" 1\r\n",
        b"1\r\nA",
        b"1\r\nAB\r\n0\r\n\r\n",
        b"5\r\nhello",
        b"5\r\nhel",
        b"5\r\nhelloX\r\n0\r\n\r\n",
        b"FFFFFFFFFFFFFFFF\r\n",
        b"7FFFFFFFFFFFFFFF\r\n",
        b"5\r\nhello\r\nZZZ\r\n",
    ]:
        add("http_decode_chunked", [bad], [False, b""])

    return cases


def next_open_crlf(raw, start=0):
    return raw.find(b"\r\n", start)


# ---------------------------------------------------------------------------
# Pure harness
# ---------------------------------------------------------------------------


def run_pure_case(pure_bnr, root, args, expected):
    cmd = [BINARIC, "run", str(pure_bnr), "--root", root, "--fuel", "unlimited", "--"]
    cmd += [fmt_arg(a) for a in args]
    p = run_cmd(cmd, timeout=60)
    if p.returncode != 0:
        fail(f"{root} {args!r}: binaric run exit {p.returncode}: {p.stderr[:300]}")
        return
    lines = split_out(p.stdout)
    if len(lines) != len(expected):
        fail(f"{root} {args!r}: expected {len(expected)} results, got {len(lines)}: {lines!r}")
        return
    for i, (line, exp) in enumerate(zip(lines, expected)):
        try:
            if isinstance(exp, bool):
                got = parse_bool(line)
            elif isinstance(exp, int):
                got = int(line)
            elif isinstance(exp, str):
                got = line
            elif isinstance(exp, bytes):
                got = parse_bytes_line(line)
            else:
                raise ValueError(f"unsupported expected type {type(exp)}")
        except Exception as e:
            fail(f"{root} {args!r} result[{i}]: parse error {e} (line={line!r})")
            return
        if got != exp:
            fail(f"{root} {args!r} result[{i}]: expected {exp!r}, got {got!r}")
            return
    ok(root)


# ---------------------------------------------------------------------------
# Live client servers
# ---------------------------------------------------------------------------

BIG_BODY = bytes((i % 251) for i in range(96000))
GZIP_PAYLOAD = b"gzipped payload " * 10
TLS_BODY = b"hello tls world"
CHUNKED_PARTS = [b"chunked-", b"body-", b"0123456789"]
CHUNKED_EXPECTED = b"".join(CHUNKED_PARTS)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _send_fixed(self, body, extra=None):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            if self.path == "/fixed":
                self._send_fixed(b"hello world")
            elif self.path == "/chunked":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for idx, part in enumerate(CHUNKED_PARTS):
                    ext = b";ext=1" if idx == 1 else b""
                    self.wfile.write(f"{len(part):x}".encode() + ext + b"\r\n" + part + b"\r\n")
                self.wfile.write(b"0\r\nX-Trailer: yes\r\n\r\n")
                self.close_connection = True
            elif self.path == "/gzip":
                gz = gzip.compress(GZIP_PAYLOAD)
                self._send_fixed(gz, {"Content-Encoding": "gzip"})
            elif self.path == "/big":
                self._send_fixed(BIG_BODY)
            elif self.path == "/oversize":
                self._send_fixed(b"X" * 4096)
            elif self.path == "/stall":
                time.sleep(1.2)
                try:
                    self._send_fixed(b"late")
                except Exception:
                    pass
                self.close_connection = True
            elif self.path == "/tls":
                self._send_fixed(TLS_BODY)
            else:
                body = b"not found"
                self.send_response(404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class TLSServer(Server):
    def __init__(self, addr, handler, ctx):
        self.ctx = ctx
        super().__init__(addr, handler)

    def get_request(self):
        sock, addr = self.socket.accept()
        return self.ctx.wrap_socket(sock, server_side=True), addr


def make_cert_fixture(dirpath):
    ca_key = dirpath / "ca.key"
    ca_pem = dirpath / "ca.pem"
    leaf_key = dirpath / "leaf.key"
    leaf_csr = dirpath / "leaf.csr"
    leaf_pem = dirpath / "leaf.pem"
    ext = dirpath / "ext.cnf"
    ext.write_text(
        "basicConstraints=CA:FALSE\n"
        "keyUsage=digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        "subjectAltName=DNS:localhost\n"
    )
    run_cmd(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(ca_key), "-out", str(ca_pem), "-days", "1",
            "-subj", "/CN=Test CA",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        ],
        timeout=60,
    )
    assert ca_pem.exists(), "failed to create CA cert"
    run_cmd(
        [
            "openssl", "req", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(leaf_key), "-out", str(leaf_csr),
            "-subj", "/CN=localhost",
        ],
        timeout=60,
    )
    run_cmd(
        [
            "openssl", "x509", "-req", "-in", str(leaf_csr),
            "-CA", str(ca_pem), "-CAkey", str(ca_key), "-CAcreateserial",
            "-out", str(leaf_pem), "-days", "1", "-extfile", str(ext),
        ],
        timeout=60,
    )
    assert leaf_pem.exists(), "failed to create leaf cert"
    return ca_pem, leaf_pem, leaf_key


def parse_client_out(out):
    lines = split_out(out)
    if len(lines) < 5:
        raise ValueError(f"expected 5 client result lines, got {lines!r}")
    return {
        "ok": parse_bool(lines[0]),
        "status": int(lines[1]),
        "headers": parse_bytes_line(lines[2]),
        "body": parse_bytes_line(lines[3]),
        "err": int(lines[4]),
    }


def run_client_bnr(client_bnr, root, args, tls_ca=None):
    cmd = [
        BINARIC, "run", str(client_bnr), "--root", root,
        "--allow-net", "any", "--allow-crypto", "--fuel", "unlimited",
    ]
    if tls_ca is not None:
        cmd += ["--tls-ca", str(tls_ca)]
    cmd += ["--"] + [fmt_arg(a) for a in args]
    return run_cmd(cmd, timeout=60)


def run_client_elf(elf, args, tls_ca=None):
    cmd = [str(elf)]
    if tls_ca is not None:
        cmd += ["--tls-ca", str(tls_ca)]
    cmd += ["--"] + [fmt_arg(a) for a in args]
    return run_cmd(cmd, timeout=60)


def check_client_result(label, p, exp_ok, exp_status=None, exp_body=None, exp_err=None):
    if p.returncode != 0:
        fail(f"{label}: exit {p.returncode}: {p.stderr[:300]}")
        return
    try:
        r = parse_client_out(p.stdout)
    except Exception as e:
        fail(f"{label}: parse output failed: {e}; stdout={p.stdout[:300]!r} stderr={p.stderr[:200]!r}")
        return
    if r["ok"] != exp_ok:
        fail(f"{label}: ok expected {exp_ok}, got {r}")
        return
    if exp_status is not None and r["status"] != exp_status:
        fail(f"{label}: status expected {exp_status}, got {r}")
        return
    if exp_body is not None and r["body"] != exp_body:
        fail(f"{label}: body mismatch (len {len(r['body'])} vs {len(exp_body)})")
        return
    if exp_err is not None and r["err"] != exp_err:
        fail(f"{label}: err expected {exp_err}, got {r['err']}")
        return
    ok(label)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    global CHECKS
    with tempfile.TemporaryDirectory(prefix="binaric-http-wire-oracle-") as td:
        work = Path(td)
        # Copy project sources into the temporary directory so the repo store is untouched.
        shutil.copy2(REPO / "binaric.json", work / "binaric.json")
        shutil.copytree(REPO / "lib", work / "lib")
        shutil.copytree(REPO / "test", work / "test", ignore=shutil.ignore_patterns("oracle.py", "__pycache__"))

        # Import lib + test into the temporary store and build both bundles.
        p = run_cmd([BINARIC, "project", "import-dir", "lib", "--store", ".binaric"], cwd=work)
        if p.returncode != 0:
            print(p.stderr)
            return 2
        p = run_cmd([BINARIC, "project", "import-dir", "test", "--store", ".binaric"], cwd=work)
        if p.returncode != 0:
            print(p.stderr)
            return 2
        p = run_cmd([BINARIC, "project", "build", "--all"], cwd=work)
        if p.returncode != 0:
            print(p.stdout)
            print(p.stderr)
            return 2
        pure_bnr = work / "dist" / "binaric-http-wire-pure.bnr"
        client_bnr = work / "dist" / "binaric-http-client.bnr"
        if not pure_bnr.exists() or not client_bnr.exists():
            print("bundle build did not produce expected artifacts")
            return 2

        # ---- pure tests ----
        cases = build_pure_cases()
        for root, args, expected in cases:
            run_pure_case(pure_bnr, root, args, expected)
        print(f"pure: {len(cases)} cases")

        # ---- compile native ELFs for client roots ----
        elf_plain = work / "elf_plain"
        elf_tls = work / "elf_tls"
        for root, out in [("http_get_plain", elf_plain), ("http_get_tls", elf_tls)]:
            p = run_cmd(
                [BINARIC, "compile", str(client_bnr), "--root", root, "-o", str(out)],
                cwd=work,
                timeout=120,
            )
            if p.returncode != 0 or not out.exists():
                fail(f"compile {root} failed: exit {p.returncode}: {p.stderr[:300]}")
        elf_ready = elf_plain.exists() and elf_tls.exists()

        # ---- live servers ----
        plain_srv = Server(("127.0.0.1", 0), Handler)
        plain_port = plain_srv.server_address[1]
        threading.Thread(target=plain_srv.serve_forever, daemon=True).start()

        ca_pem, leaf_pem, leaf_key = make_cert_fixture(work)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(leaf_pem), str(leaf_key))
        try:
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        except Exception:
            pass
        tls_srv = TLSServer(("127.0.0.1", 0), Handler, ctx)
        tls_port = tls_srv.server_address[1]
        threading.Thread(target=tls_srv.serve_forever, daemon=True).start()

        try:
            # plain scenarios: each tested via bundle and via compiled ELF
            scenarios = [
                ("fixed", "/fixed", 2000, 1 << 20, True, 200, b"hello world", 0),
                ("chunked", "/chunked", 2000, 1 << 20, True, 200, CHUNKED_EXPECTED, 0),
                ("gzip", "/gzip", 2000, 1 << 20, True, 200, GZIP_PAYLOAD, 0),
                ("big", "/big", 5000, 1 << 20, True, 200, BIG_BODY, 0),
                ("oversize", "/oversize", 2000, 512, False, 0, b"", 27),
                ("timeout", "/stall", 250, 1 << 20, False, 0, b"", 110),
            ]
            for name, path, tmo, maxr, exp_ok, exp_status, exp_body, exp_err in scenarios:
                args = ["127.0.0.1", plain_port, path, tmo, maxr]
                p = run_client_bnr(client_bnr, "http_get_plain", args)
                check_client_result(f"bnr plain {name}", p, exp_ok, exp_status, exp_body, exp_err)
                if elf_ready:
                    p = run_client_elf(elf_plain, args)
                    check_client_result(f"elf plain {name}", p, exp_ok, exp_status, exp_body, exp_err)

            # TLS scenarios via bundle and ELF
            tls_scenarios = [
                ("tls-fixed", "/tls", TLS_BODY),
                ("tls-gzip", "/gzip", GZIP_PAYLOAD),
            ]
            for name, path, exp_body in tls_scenarios:
                args = ["localhost", tls_port, path, 5000, 1 << 20]
                p = run_client_bnr(client_bnr, "http_get_tls", args, tls_ca=ca_pem)
                check_client_result(f"bnr {name}", p, True, 200, exp_body, 0)
                if elf_ready:
                    p = run_client_elf(elf_tls, args, tls_ca=ca_pem)
                    check_client_result(f"elf {name}", p, True, 200, exp_body, 0)
        finally:
            plain_srv.shutdown()
            plain_srv.server_close()
            tls_srv.shutdown()
            tls_srv.server_close()

    if FAILURES:
        print(f"{len(FAILURES)} failure(s)")
        return 1
    print(f"ALL PASS ({CHECKS} checks incl. {len(cases)} pure cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
