"""A small WebSocket client (RFC 6455) on the standard library, for cloud live subtitles (live.py <-> the clarie-live relay).
Bundling a WebSocket package would change the app's Python environment, i.e. a full app update instead of a hot patch.

Supports wss:// (TLS with the system's certificates via truststore, set up by core) and ws://, an HTTPS proxy from the
environment (CONNECT), custom handshake headers, text / binary messages, ping / pong and close. send_* may be called from
any thread; recv() from one reader thread."""
import base64, hashlib, json, os, socket, ssl, struct, sys, threading, time, urllib.parse, urllib.request

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WSError(Exception):
    pass


class HandshakeError(WSError):
    """The server answered the upgrade with an HTTP error (status, body: the relay's {"error": ...}). blocked: Cloudflare's own
    security (a challenge page, a firewall rule) answered, not the relay."""
    def __init__(self, status, body, headers=None):
        h = headers or {}
        self.status, self.body = status, body
        self.blocked = bool(h.get("cf-mitigated")) or (h.get("server", "").lower() == "cloudflare" and "text/html" in h.get("content-type", ""))
        super().__init__(f"HTTP {status}" + (" (blocked by the network edge)" if self.blocked else "") + f": {body[:200]!r}")


def _user_agent():
    """Clarie/<build> (<platform>): a client with no User-Agent at all looks like a bot to Cloudflare's browser check."""
    try:
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "version.json"), encoding="utf-8") as f:
            build = json.load(f).get("build") or "dev"
    except (OSError, ValueError): build = "dev"
    return f"Clarie/{build} ({'Windows' if sys.platform == 'win32' else 'macOS' if sys.platform == 'darwin' else sys.platform})"


USER_AGENT = _user_agent()


class Closed(WSError):
    pass


def _proxy_for(host, secure):
    proxies = urllib.request.getproxies()
    p = proxies.get("https" if secure else "http")
    if not p or urllib.request.proxy_bypass(host): return None
    u = urllib.parse.urlsplit(p if "://" in p else "http://" + p)
    return u.hostname, u.port or 8080, (u.username, u.password) if u.username else None


def _connect(host, port, secure, timeout):
    px = _proxy_for(host, secure)
    if not px: return socket.create_connection((host, port), timeout=timeout)
    s = socket.create_connection(px[:2], timeout=timeout)
    req = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n"
    if px[2]: req += "Proxy-Authorization: Basic " + base64.b64encode(f"{px[2][0]}:{px[2][1] or ''}".encode()).decode() + "\r\n"
    s.sendall((req + "\r\n").encode())
    head = _read_head(s)[0]
    if not head.split(b"\r\n", 1)[0].split(b" ")[1:2] == [b"200"]: s.close(); raise WSError("proxy refused: " + head[:120].decode(errors="replace"))
    return s


def _read_head(s):
    """Read an HTTP response head. Returns (head bytes, whatever was read after it)."""
    data = b""
    while b"\r\n\r\n" not in data:
        d = s.recv(4096)
        if not d: raise WSError("connection closed during the handshake")
        data += d
        if len(data) > 65536: raise WSError("handshake response too long")
    head, rest = data.split(b"\r\n\r\n", 1)
    return head, rest


class WebSocket:
    def __init__(self, url, headers=None, timeout=15):
        u = urllib.parse.urlsplit(url)
        secure = u.scheme == "wss"
        host, port = u.hostname, u.port or (443 if secure else 80)
        s = _connect(host, port, secure, timeout)
        if secure: s = ssl.create_default_context().wrap_socket(s, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        lines = [f"GET {path} HTTP/1.1", f"Host: {host}" + (f":{u.port}" if u.port else ""), "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", f"User-Agent: {USER_AGENT}"] \
            + [f"{k}: {v}" for k, v in (headers or {}).items()]
        s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head, rest = _read_head(s)
        status_line, *hdr = head.decode("latin-1").split("\r\n")
        status = int(status_line.split(" ")[1])
        h = {k.strip().lower(): v.strip() for k, v in (x.split(":", 1) for x in hdr if ":" in x)}
        if status != 101:
            n = int(h.get("content-length") or 0); body = rest
            while len(body) < n:
                d = s.recv(4096)
                if not d: break
                body += d
            s.close(); raise HandshakeError(status, body.decode("utf-8", "replace"), h)
        want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if h.get("sec-websocket-accept") != want: s.close(); raise WSError("bad Sec-WebSocket-Accept")
        s.settimeout(None)
        self.sock, self.buf, self.wlock, self.closed = s, rest, threading.Lock(), False

    # ---------------------------------------------------------------- sending
    def _send(self, op, payload):
        if self.closed: raise Closed("closed")
        n = len(payload)
        head = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536
                                       else bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        if n:   # mask with numpy-free XOR: int arithmetic over the whole payload is fast enough for 100 ms audio packets
            m = int.from_bytes((mask * (n // 4 + 1))[:n], "big")
            payload = (int.from_bytes(payload, "big") ^ m).to_bytes(n, "big")
        try:
            with self.wlock: self.sock.sendall(head + mask + payload)
        except OSError as e:
            self.closed = True; raise Closed(str(e))

    def send_text(self, text): self._send(0x1, text.encode("utf-8"))

    def send_binary(self, data): self._send(0x2, bytes(data))

    def close(self, code=1000):
        if self.closed: return
        try: self._send(0x8, struct.pack(">H", code))
        except WSError: pass
        self.closed = True
        try: self.sock.shutdown(socket.SHUT_RDWR)
        except OSError: pass
        try: self.sock.close()
        except OSError: pass

    # ---------------------------------------------------------------- receiving
    def _need(self, n):
        while len(self.buf) < n:
            try: d = self.sock.recv(65536)
            except OSError: d = b""
            if not d: self.closed = True; raise Closed("connection closed")
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv(self):
        """The next message: str (text) or bytes (binary). Raises Closed when the connection ends."""
        parts, first = [], None
        while True:
            b0, b1 = self._need(2)
            fin, op, masked, n = b0 & 0x80, b0 & 0x0f, b1 & 0x80, b1 & 0x7f
            if n == 126: n = struct.unpack(">H", self._need(2))[0]
            elif n == 127: n = struct.unpack(">Q", self._need(8))[0]
            mask = self._need(4) if masked else None
            data = self._need(n) if n else b""
            if mask: data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
            if op == 0x8:
                code = struct.unpack(">H", data[:2])[0] if len(data) >= 2 else 1005
                try: self._send(0x8, data[:2])
                except WSError: pass
                self.closed = True; raise Closed(f"closed by server ({code} {data[2:].decode('utf-8', 'replace')})")
            if op == 0x9:
                try: self._send(0xA, data)
                except WSError: pass
                continue
            if op == 0xA: continue
            if op in (0x1, 0x2): first, parts = op, [data]
            elif op == 0x0: parts.append(data)
            if fin and first:
                msg = b"".join(parts)
                return msg.decode("utf-8") if first == 0x1 else msg


# ---------------------------------------------------------------- the same over plain HTTPS
class HTTPClient:
    """Requests to one host on one kept-alive connection (through a proxy if one is set). For one thread at a time."""
    def __init__(self, url, timeout=20):
        u = urllib.parse.urlsplit(url)
        self.secure = u.scheme in ("wss", "https")
        self.host, self.port, self.timeout = u.hostname, u.port or (443 if self.secure else 80), timeout
        self.base, self.query, self.conn = u.path.rstrip("/"), u.query, None

    def _connection(self):
        import http.client
        if self.conn: return self.conn
        px = _proxy_for(self.host, self.secure)
        target = px[:2] if px else (self.host, self.port)
        if self.secure: c = http.client.HTTPSConnection(*target, timeout=self.timeout, context=ssl.create_default_context())
        else: c = http.client.HTTPConnection(*target, timeout=self.timeout)
        if px:
            hdr = {"Proxy-Authorization": "Basic " + base64.b64encode(f"{px[2][0]}:{px[2][1] or ''}".encode()).decode()} if px[2] else None
            c.set_tunnel(self.host, self.port, headers=hdr)
        self.conn = c
        return c

    def _drop(self):
        if self.conn:
            try: self.conn.close()
            except Exception: pass
        self.conn = None

    def _request(self, method, path, body, headers):
        c = self._connection()
        try:
            c.request(method, path, body=body, headers=dict(headers, **{"User-Agent": USER_AGENT}))
            r = c.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        except Exception:
            self._drop(); raise


class HTTPStream(HTTPClient):
    """Cloud subtitles over ordinary HTTPS requests (the relay's /v1/live/open + /v1/live/push), for networks that block
    WebSockets: company firewalls and proxies often do, while the rest of the app (all plain HTTPS) works there.

    Same interface as WebSocket for cloudasr.py: send_binary (audio), send_text ('{"type":"end"}'), recv (the relay's messages
    as JSON text; Closed at the end), close, closed. A pump thread sends what has been queued every INTERVAL on one kept-alive
    connection and collects the messages in each answer. A failed request is retried with the same seq (the relay doesn't use
    its audio twice); if the relay is gone, or retries fail, the stream closes and cloudasr reconnects as for a WebSocket."""
    INTERVAL, IDLE_INTERVAL, TRIES = 0.3, 1.0, 4

    def __init__(self, url, headers=None, hotwords=(), timeout=20):
        """url: the WebSocket address (wss://host/v1/live?session=...): the same host and session over https."""
        import queue
        super().__init__(url, timeout)
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.buf, self.ending, self.end_sent, self.closed = bytearray(), False, False, False
        self.seq, self.ack, self.q = 0, 0, queue.Queue()
        body = json.dumps({"hotwords": [h for h in hotwords if isinstance(h, str)][:100]}, ensure_ascii=False).encode()
        status, h, data = self._request("POST", f"{self.base}/open?{self.query}", body,
                                        dict(headers or {}, **{"Content-Type": "application/json"}))
        if status != 200: self._drop(); raise HandshakeError(status, data.decode("utf-8", "replace"), h)
        d = json.loads(data)
        self.cid, self.key = d["conn"], d["key"]
        self._take(d)
        threading.Thread(target=self._pump, daemon=True, name="cloud-https").start()

    def _take(self, d):
        for m in d.get("messages") or []:
            if m.get("id", 0) > self.ack:
                self.ack = m["id"]; self.q.put(json.dumps(m, ensure_ascii=False))
        if d.get("closed"): self._finish()

    def _finish(self):
        if not self.closed:
            self.closed = True; self.q.put(None); self.wake.set()

    # ---------------------------------------------------------------- the pump
    def _pump(self):
        busy = time.time()
        while not self.closed:
            self.wake.wait(self.INTERVAL if time.time() - busy < 10 else self.IDLE_INTERVAL)
            self.wake.clear()
            if self.closed: break
            with self.lock:
                audio, self.buf = bytes(self.buf), bytearray()
                end = self.ending and not self.end_sent
            if audio: busy = time.time()
            self.seq += 1
            path = (f"{self.base}/push?c={self.cid}&seq={self.seq}&ack={self.ack}" + ("&end=1" if end else "")
                    + ("&wait=8000" if self.end_sent or end else ""))     # after the end: wait at the relay for the last results
            for i in range(self.TRIES):
                try:
                    status, _, data = self._request("POST", path, audio, {"X-Clarie-Key": self.key, "Content-Type": "application/octet-stream"})
                except Exception:
                    if i == self.TRIES - 1 or self.closed: return self._finish()
                    time.sleep(0.5 * 2 ** i); continue
                if status != 200: return self._finish()           # 410: the relay restarted; 401: not ours any more
                if end: self.end_sent = True
                self._take(json.loads(data)); break
            if self.end_sent: self.wake.set()                        # keep collecting until the relay says it's done

    # ---------------------------------------------------------------- the WebSocket interface
    def send_binary(self, data):
        if self.closed: raise Closed("closed")
        with self.lock: self.buf += data
        if len(self.buf) >= 32000: self.wake.set()                   # a second of audio waiting: send now

    def send_text(self, text):
        if self.closed: raise Closed("closed")
        try: m = json.loads(text)
        except ValueError: return
        if m.get("type") == "end":
            with self.lock: self.ending = True
            self.wake.set()

    def recv(self):
        m = self.q.get()
        if m is None: raise Closed("connection closed")
        return m

    def close(self, code=1000):
        self._finish(); self._drop()
