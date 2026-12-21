# FEEDBACK — binaric-http-wire

Compiler / skill friction encountered while building `binaric-http-wire`:

1. **Linear capability conservation across `call`.** A helper program that accepts a
   caller-owned linear cap (for example `(cap conn)` or `(cap tls)`) and consumes it
   internally via a `/2` total close is rejected at the caller:
   `structural invariant violation: node NodeId(N) violates linear capability conservation: in={Conn: 1}, out={}`
   (or `in={Conn: 1, Tls: 1}, out={Conn: 1}` if only one cap is returned).
   The skill says a helper *can* open, use and close its own caps, but does not spell out
   that a helper cannot consume a cap passed in from the caller. Workaround used here:
   every helper returns all linear caps it received (`h_plain_exchange` and
   `h_tls_exchange` return caps), and the root closes them with `conn_close/2` /
   `tls_close/2` (using `seq` to order `conn_close/2` after `tls_close/2`).
   Clarifying this in the skill (or crediting a callee's `/2` destroys across the call
   boundary) would avoid the confusing node-level error.

2. **Effect closure vs. per-root intent.** `http_get_plain` delegates to
   `http_request_raw` per the task spec, so its transitive effect closure includes
   `crypto` (from `tls_connect` / `tls_close/2`) even when `use_tls = false`. The bundle
   audit correctly reports `["net", "crypto"]` for the client bundle; README documents
   all three client roots as `["net", "crypto"]`.

3. **Theta state names.** Theta body bindings must use the exact names declared in the
   state list (`(%l_off i64 0)` -> body must reference `%l_off`, not a new alias);
   a bare alias binding `(%x %y)` is also not accepted. Error messages are clear once
   you hit them, but worth a one-line note in the skill.

4. **Large pure-test arguments.** There is no stdin/file input path for passing a huge
   `bytes` argument to a pure root via `binaric run <bundle>`; `0x<hex>` doubles the
   size and a >80 KiB body exceeds Linux's per-argument `MAX_ARG_STRLEN` (128 KiB).
   `test/oracle.py` therefore passes the large chunked raw body as a UTF-8 positional
   (all-ASCII) rather than `0x` hex. An explicit `--arg-file`/stdin option would make
   large pure tests more ergonomic.

5. **Output format drift between commands (minor).** `binaric store run` prints a single
   JSON object with Rust `Debug` results (`Bytes(#x"…")`), while `binaric run <bundle>`
   prints one result per line on stdout (bytes as `#x"…"`) and `results=[…]` on stderr
   (`Bytes([..])`). `oracle.py` parses the line-oriented stdout of `binaric run` and the
   compiled ELF, which is consistent across both execution modes.
