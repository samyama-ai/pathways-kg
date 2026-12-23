"""A samyama server for the build and check steps: a temporary one with a snapshot
loaded, or one already running (--url).

The generators never use this: they read the snapshot with sgsnap.py. Only
queries/build.sh and icons/build.sh need a server, to run the queries and to
have the style checked the way Insight's server checks it.

    srv = Server(url=None, binary="samyama")   # starts `samyama --ephemeral` on free ports
    srv.load("pathways.sgsnap")                  # POST /api/snapshot/import
    records, error, ms = srv.query("MATCH (n) RETURN count(n)", {}, read_only=True)
    status, body = srv.put_icons(style_dict)     # PUT /api/icons
    srv.close()                                  # stops the server it started, and only that one

Standard library only; curl on PATH uploads the snapshot.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

QUERY_TIMEOUT = 120  # seconds per query


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server:
    def __init__(self, url=None, binary=None, graph="default"):
        self.proc = None
        self.tmp = None
        self.graph = graph
        if url:
            self.url = url.rstrip("/")
            return
        binary = binary or os.environ.get("SAMYAMA") or shutil.which("samyama")
        if not binary or not shutil.which(binary):
            sys.exit("samyama binary not found: set SAMYAMA=/path/to/samyama (v1.20 or later), or pass --url")
        http, resp = free_port(), free_port()
        self.tmp = tempfile.mkdtemp(prefix="samyama-check-")
        log = open(os.path.join(self.tmp, "server.log"), "w")
        self.proc = subprocess.Popen(
            [binary, "--ephemeral", "--port", str(resp), "--http-port", str(http)],
            stdout=log, stderr=subprocess.STDOUT, cwd=self.tmp)
        self.url = f"http://127.0.0.1:{http}"
        for _ in range(60):
            try:
                urllib.request.urlopen(self.url + "/api/status", timeout=2)
                return
            except Exception:
                if self.proc.poll() is not None:
                    sys.exit(f"samyama exited at start-up; see {log.name}")
                time.sleep(1)
        self.close()
        sys.exit("samyama did not start within 60 s")

    def load(self, snapshot):
        out = subprocess.run(
            ["curl", "-s", "-S", "-F", f"file=@{snapshot}", self.url + "/api/snapshot/import"],
            capture_output=True, text=True)
        if out.returncode != 0 or '"error"' in out.stdout[:300]:
            self.close()
            sys.exit(f"snapshot import failed: {out.stderr or out.stdout[:400]}")

    def _call(self, method, path, body=None, timeout=QUERY_TIMEOUT):
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            raw = e.read() or b"{}"
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, {"error": raw.decode("utf-8", "replace")[:400]}

    def query(self, cypher, params=None, read_only=True):
        """(records, error, elapsed ms). A statement that writes is refused when read_only."""
        try:
            _, d = self._call("POST", "/api/query", {"query": cypher, "params": params or {},
                                                     "read_only": read_only, "graph": self.graph})
        except Exception as e:  # timeout, connection reset
            return None, str(e), 0
        if "error" in d:
            return None, str(d["error"]).split("\n")[0], 0
        return d.get("records") or [], None, (d.get("stats") or {}).get("elapsed_ms", 0)

    def put_icons(self, style):
        q = urllib.parse.urlencode({"graph": self.graph})
        return self._call("PUT", f"/api/icons?{q}", style, timeout=30)

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
