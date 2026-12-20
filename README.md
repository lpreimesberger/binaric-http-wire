# binaric-http-wire

A clean, reusable Binaric library providing HTTP/1.1 framing (pure) and a bounded HTTP/HTTPS client.

## Targets

- **binaric-http-wire-pure** (pure effects): 8 functions for HTTP parsing and formatting.
- **binaric-http-client** (net/crypto effects): 3 functions for HTTP client operations.

## Public Roots

| Function | Signature | Effect |
|----------|-----------|--------|
| http_parse_req_line | `(bytes raw) -> (bool str str str)` | `[]`
| http_parse_resp_line | `(bytes raw) -> (bool str i64 str)` | `[]`
| http_header_get | `(bytes raw str) -> (bool str)` | `[]`
| http_body_offset | `(bytes raw) -> (bool i64)` | `[]`
| http_format_request | `(str method str host str target str extra_headers bytes body) -> (bytes)` | `[]`
| http_format_response | `(i64 status str reason str content_type str extra_headers bytes body) -> (bytes)` | `[]`
| http_decode_chunked | `(bytes raw_body) -> (bool bytes)` | `[]`
| http_reason_phrase | `(i64 status) -> (str)` | `[]`
| http_request_raw | `((cap net) bytes host i64 port bool bytes i64 i64) -> ((cap net) bool i64 bytes bytes i64)` | `["net", "crypto"]`
| http_get_plain | `((cap net) bytes host i64 port str target i64 i64) -> ((cap net) bool i64 bytes bytes i64)` | `["net"]`
| http_get_tls | `((cap net) bytes host i64 port str target i64 i64) -> ((cap net) bool i64 bytes bytes i64)` | `["net", "crypto"]`

## TLS CA Note

For TLS connections, use a CA:TRUE certificate (not self-signed) for `--tls-ca` (webpki rejects raw self-signed leaves).

## Build & Test

```bash
binaric project check
binaric project test
binaric project build --all
```

Run live client tests via `test/oracle.py` (see [test/oracle.py](test/oracle.py)).