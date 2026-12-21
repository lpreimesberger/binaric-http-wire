# binaric-http-wire

A clean, reusable Binaric library providing HTTP/1.1 framing (pure) and a bounded HTTP/HTTPS client.

## Targets

- **binaric-http-wire-pure** (`[]` pure effects): 8 functions for HTTP/1.1 parsing, formatting, and chunked decoding. Output: `dist/binaric-http-wire-pure.bnr`.
- **binaric-http-client** (`["net", "crypto"]` effects): bounded HTTP/1.1 client over plain TCP and TLS 1.3. Output: `dist/binaric-http-client.bnr`.

## Public Roots

| Function | Signature | Effects |
|----------|-----------|---------|
| `http_parse_req_line` | `(bytes raw) -> (bool str str str)` | `[]` |
| `http_parse_resp_line` | `(bytes raw) -> (bool str i64 str)` | `[]` |
| `http_header_get` | `(bytes raw str) -> (bool str)` | `[]` |
| `http_body_offset` | `(bytes raw) -> (bool i64)` | `[]` |
| `http_format_request` | `(str method str host str target str extra_headers bytes body) -> (bytes)` | `[]` |
| `http_format_response` | `(i64 status str reason str content_type str extra_headers bytes body) -> (bytes)` | `[]` |
| `http_decode_chunked` | `(bytes raw_body) -> (bool bytes)` | `[]` |
| `http_reason_phrase` | `(i64 status) -> (str)` | `[]` |
| `http_request_raw` | `((cap net) bytes host i64 port bool bytes req i64 timeout_ms i64 max_resp_bytes) -> ((cap net) bool i64 bytes bytes i64)` | `["net", "crypto"]` |
| `http_get_plain` | `((cap net) bytes host i64 port str target i64 timeout_ms i64 max_resp_bytes) -> ((cap net) bool i64 bytes bytes i64)` | `["net", "crypto"]` |
| `http_get_tls` | `((cap net) bytes host i64 port str target i64 timeout_ms i64 max_resp_bytes) -> ((cap net) bool i64 bytes bytes i64)` | `["net", "crypto"]` |

`http_request_raw` and the `http_get_*` roots return `(net, ok, status, raw_headers, body, err)`. `http_get_plain` delegates to `http_request_raw` with `use_tls = false`, so its transitive effect closure includes `crypto` (from the shared TLS path), as does the client bundle.

## TLS CA Note

For TLS connections, use a CA:TRUE certificate (not self-signed) for `--tls-ca` (webpki rejects raw self-signed leaves). The CA must have signed a leaf certificate whose SAN matches the host (for example `DNS:localhost`).

## Published packages

The library ships as two signed packages in one catalog published at
<https://lpreimesberger.github.io/binaric-http-wire>. Trust keys are committed
in [`keys/`](keys/).

| package | effects | bundle id |
| --- | --- | --- |
| `binaric-http-wire-pure` | none (pure) | `66e0ed6dedf735b0cc21234f53b12348fbb21e7989fb9ecd4b1a8d52f5f04fcb` |
| `binaric-http-client` | `net`, `crypto` | `4db6160246a09eefe24ef2bdd90455931c8f291cb449add97fa798f3859e3382` |

Both records are `seq` 1, license `MIT`, author fingerprint
`d330227ca04ca3303d74d0ba31b67f207725f0b8c671b6077db85fb6a218e023`.

```sh
binaric pkg search --index https://lpreimesberger.github.io/binaric-http-wire \
  --trust keys/catalog.bpub.json
```

## Build & Test

```bash
binaric project check
binaric project test
binaric project build --all
```

Verify bundle roots and effects:

```bash
binaric bundle inspect dist/binaric-http-wire-pure.bnr   # 8 roots, effects []
binaric bundle inspect dist/binaric-http-client.bnr      # 3 roots, effects net+crypto
```

Run the pure oracle and live client tests (plain HTTP, chunked, gzip, >80 KiB, oversize, timeout, TLS 1.3, bundle + compiled ELF):

```bash
python3 test/oracle.py
```

The oracle copies the project into a temporary directory and uses a temporary store, so the repository `.binaric/` and `dist/` are not modified.

Run a client root directly from the bundle:

```bash
binaric run dist/binaric-http-client.bnr --root http_get_plain \
  --allow-net any --allow-crypto --fuel unlimited -- \
  127.0.0.1 8080 / 5000 1048576
```

For TLS add `--tls-ca <ca.pem>` and connect with host `localhost`/a matching SAN:

```bash
binaric run dist/binaric-http-client.bnr --root http_get_tls \
  --allow-net any --allow-crypto --tls-ca ca.pem --fuel unlimited -- \
  localhost 8443 / 5000 1048576
```

Or compile a native ELF for a root:

```bash
binaric compile dist/binaric-http-client.bnr --root http_get_plain -o http_get_plain
./http_get_plain -- 127.0.0.1 8080 / 5000 1048576
```
