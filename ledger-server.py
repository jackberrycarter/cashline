#!/usr/bin/env python3
"""
Cashline server. Serves register.html and stores the ledger as a real
file on disk, so it can actually be backed up.

Standard library only - no pip, no venv, no dependencies.

  python3 ledger-server.py --dir /srv/ledger --port 8787

Endpoints:
  GET  /                    -> register.html
  GET  /api/ping            -> {"ledger": true}      (the app probes this)
  GET  /api/setup/status    -> {"hasData": ..., "bankSyncConfigured": ...}
  POST /api/setup/simplefin -> claim a SimpleFIN setup token, test, or clear
  GET  /api/data            -> current ledger JSON
  PUT  /api/data            -> replace ledger JSON (atomic write + rolling snapshots)
  GET  /api/bank-sync       -> pulls accounts+transactions from SimpleFIN and hands
                               back a trimmed JSON blob; the frontend does all the
                               matching. Reads the access URL from
                               simplefin-access-url in --dir (never sent to the
                               browser). ?since=<unix ts>, defaults to 90 days back.

Bind to the LAN only. Do not port-forward this and do not put it behind a
public tunnel; it has no authentication and it is your household finances.
"""

import argparse
import contextlib
import base64
import datetime
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOCK = threading.Lock()
MAX_BODY = 8 * 1024 * 1024  # 8 MB ceiling; a big ledger is ~1 MB
SNAPSHOTS = 30  # rolling in-place snapshots
ACCESS_URL_NAME = "simplefin-access-url"


class Handler(BaseHTTPRequestHandler):
    server_version = "ledger/1.0"

    # ---------- helpers ----------
    def _send(self, code, body=b"", ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode("utf-8"))

    def _serve_page(self, name):
        page = os.path.join(self.server.data_dir, name)
        if not os.path.exists(page):
            alt = os.path.join(self.server.app_dir, name)
            if os.path.exists(alt):
                page = alt
            else:
                return self._send(
                    404, ("%s not found in data dir" % name).encode(), "text/plain"
                )
        with open(page, "rb") as fh:
            return self._send(200, fh.read(), "text/html; charset=utf-8")

    @property
    def data_file(self):
        return os.path.join(self.server.data_dir, "ledger.json")

    @property
    def access_url_file(self):
        return os.path.join(self.server.data_dir, ACCESS_URL_NAME)

    def _has_saved_ledger(self):
        if not os.path.exists(self.data_file):
            return False
        try:
            with open(self.data_file, encoding="utf-8") as fh:
                parsed = json.load(fh)
            return isinstance(parsed, dict) and bool(parsed.get("accounts"))
        except Exception:
            return False

    def log_message(self, fmt, *args):
        sys.stderr.write("%s  %s\n" % (self.log_date_time_string(), fmt % args))

    # ---------- routes ----------
    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/") or "/"

        if path in ("/", "/index.html"):
            return self._serve_page("register.html")

        if path == "/retirement.html":
            return self._serve_page("retirement.html")

        if path == "/api/ping":
            return self._json(
                200,
                {
                    "ledger": True,
                    "version": 2,
                    "bankSyncConfigured": os.path.exists(self.access_url_file),
                },
            )

        if path == "/api/setup/status":
            return self._json(
                200,
                {
                    "hasData": self._has_saved_ledger(),
                    "bankSyncConfigured": os.path.exists(self.access_url_file),
                },
            )

        if path == "/api/bank-sync":
            qs = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            return self._bank_sync(qs)

        if path == "/api/data":
            with LOCK:
                if not os.path.exists(self.data_file):
                    return self._json(200, {})
                try:
                    with open(self.data_file, encoding="utf-8") as fh:
                        return self._send(200, fh.read().encode("utf-8"))
                except Exception as exc:
                    return self._json(500, {"error": str(exc)})

        return self._json(404, {"error": "not found"})

    def do_PUT(self):
        if self.path.split("?")[0].rstrip("/") != "/api/data":
            return self._json(404, {"error": "not found"})

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "bad length"})
        if length <= 0:
            return self._json(400, {"error": "empty body"})
        if length > MAX_BODY:
            return self._json(413, {"error": "body too large"})

        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception:
            return self._json(400, {"error": "not valid JSON"})
        # refuse to overwrite good data with something that isn't a ledger
        if not isinstance(parsed, dict) or "accounts" not in parsed:
            return self._json(400, {"error": "not a ledger payload"})

        with LOCK:
            try:
                self._snapshot()
                d = os.path.dirname(self.data_file)
                fd, tmp = tempfile.mkstemp(dir=d, prefix=".ledger-", suffix=".tmp")
                with os.fdopen(fd, "wb") as fh:
                    fh.write(raw)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, self.data_file)  # atomic
            except Exception as exc:
                return self._json(500, {"error": str(exc)})

        return self._json(200, {"ok": True, "bytes": len(raw)})

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        if path != "/api/setup/simplefin":
            return self._json(404, {"error": "not found"})

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "bad length"})
        if length <= 0 or length > 65536:
            return self._json(400, {"error": "invalid request body"})

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return self._json(400, {"error": "not valid JSON"})
        if not isinstance(payload, dict):
            return self._json(400, {"error": "expected JSON object"})

        return self._setup_simplefin(payload)

    def _probe_simplefin(self, access_url):
        parts = urlsplit(access_url)
        if parts.scheme != "https" or not parts.hostname or not parts.username:
            return None, "The bank access link doesn't look valid (missing HTTPS or credentials)."
        auth = base64.b64encode(
            ("%s:%s" % (parts.username, parts.password or "")).encode()
        ).decode()
        netloc = parts.hostname + (":%d" % parts.port if parts.port else "")
        base = urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))
        req = urllib.request.Request(
            "%s/accounts?balances-only=1" % base,
            headers={
                "Authorization": "Basic %s" % auth,
                "User-Agent": "Mozilla/5.0 (ledger-server)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return None, "SimpleFIN rejected that access link (check that it hasn't been revoked)."
            return None, "SimpleFIN returned an error (%d %s)." % (exc.code, exc.reason)
        except urllib.error.URLError as exc:
            return None, "Could not reach SimpleFIN: %s" % exc.reason
        except Exception:
            return None, "SimpleFIN returned unreadable data."

        accounts = [
            {"id": a.get("id"), "name": a.get("name") or "Account", "balance": a.get("balance")}
            for a in (data.get("accounts") or [])
        ]
        return {"accounts": accounts, "errors": data.get("errors") or []}, None

    def _setup_simplefin(self, payload):
        access_path = self.access_url_file

        if payload.get("clear"):
            with LOCK:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(access_path)
            return self._json(200, {"ok": True, "configured": False})

        if payload.get("testOnly"):
            if not os.path.exists(access_path):
                return self._json(400, {"error": "No bank sync is configured yet."})
            with open(access_path, encoding="utf-8") as fh:
                access_url = fh.read().strip()
            info, err = self._probe_simplefin(access_url)
            if err:
                return self._json(502, {"error": err})
            return self._json(
                200,
                {
                    "ok": True,
                    "configured": True,
                    "accounts": info["accounts"],
                    "bankErrors": info["errors"],
                },
            )

        setup_token = str(payload.get("setupToken") or "").strip()
        direct_url = str(payload.get("accessUrl") or "").strip()
        access_url = ""

        if setup_token:
            try:
                claim_url = base64.b64decode(setup_token, validate=True).decode("utf-8").strip()
            except Exception:
                return self._json(
                    400,
                    {"error": "That doesn't look like a SimpleFIN Setup Token. Copy the whole token from SimpleFIN Bridge and try again."},
                )
            parts = urlsplit(claim_url)
            if parts.scheme != "https" or not parts.hostname:
                return self._json(
                    400,
                    {"error": "That setup token didn't decode to a valid HTTPS SimpleFIN link."},
                )
            req = urllib.request.Request(
                claim_url,
                data=b"",
                method="POST",
                headers={
                    "Content-Length": "0",
                    "User-Agent": "Mozilla/5.0 (ledger-server)",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    access_url = resp.read().decode("utf-8").strip()
            except urllib.error.HTTPError as exc:
                if exc.code == 403:
                    return self._json(
                        400,
                        {"error": "SimpleFIN says that Setup Token was already used or expired. Create a fresh Setup Token in SimpleFIN Bridge and paste it here."},
                    )
                return self._json(
                    502,
                    {"error": "Could not claim token from SimpleFIN (%d %s)." % (exc.code, exc.reason)},
                )
            except urllib.error.URLError as exc:
                return self._json(502, {"error": "Could not reach SimpleFIN: %s" % exc.reason})
        elif direct_url:
            access_url = direct_url
        else:
            return self._json(400, {"error": "Paste a SimpleFIN Setup Token first."})

        info, err = self._probe_simplefin(access_url)
        if err:
            return self._json(400, {"error": err})

        with LOCK:
            try:
                d = os.path.dirname(access_path)
                os.makedirs(d, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=d, prefix=".simplefin-", suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(access_url + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                with contextlib.suppress(OSError):
                    os.chmod(tmp, 0o600)
                os.replace(tmp, access_path)
                with contextlib.suppress(OSError):
                    os.chmod(access_path, 0o600)
            except Exception as exc:
                return self._json(500, {"error": "Could not save bank link: %s" % exc})

        return self._json(
            200,
            {
                "ok": True,
                "configured": True,
                "accounts": info["accounts"],
                "bankErrors": info["errors"],
            },
        )

    # ---------- bank sync (SimpleFIN) ----------
    def _bank_sync(self, qs):
        access_path = os.path.join(self.server.data_dir, ACCESS_URL_NAME)
        if not os.path.exists(access_path):
            return self._json(503, {"error": "no bank access configured"})
        with open(access_path, encoding="utf-8") as fh:
            access_url = fh.read().strip()

        try:
            since = int(qs.get("since", ["0"])[0])
        except ValueError:
            since = 0
        if since <= 0:
            since = int(datetime.datetime.now().timestamp()) - 90 * 86400

        # pending=1 also returns not-yet-posted charges (flagged "pending");
        # the register shows them as unchecked rows until they post.
        want_pending = qs.get("pending", ["0"])[0] == "1"

        parts = urlsplit(access_url)
        auth = base64.b64encode(
            ("%s:%s" % (parts.username, parts.password)).encode()
        ).decode()
        netloc = parts.hostname + (":%d" % parts.port if parts.port else "")
        base = urlunsplit((parts.scheme, netloc, parts.path.rstrip("/"), "", ""))
        req = urllib.request.Request(
            "%s/accounts?start-date=%d%s"
            % (base, since, "&pending=1" if want_pending else ""),
            headers={
                "Authorization": "Basic %s" % auth,
                # SimpleFIN Bridge sits behind Cloudflare, which 403s
                # urllib's default "Python-urllib/x.y" UA (Cloudflare error
                # 1010) even though the same request works fine from curl.
                "User-Agent": "Mozilla/5.0 (ledger-server)",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read()
        except urllib.error.HTTPError as exc:
            return self._json(exc.code, {"error": "bank sync failed: %s" % exc.reason})
        except urllib.error.URLError as exc:
            return self._json(502, {"error": "bank sync unreachable: %s" % exc.reason})

        try:
            data = json.loads(body.decode("utf-8"))
        except Exception:
            return self._json(502, {"error": "bank returned unreadable data"})

        # Trim to just what the register needs - never forward org/holdings.
        out = {
            "accounts": [
                {
                    "id": a.get("id"),
                    "name": a.get("name"),
                    "balance": a.get("balance"),
                    "balanceDate": a.get("balance-date"),
                    "transactions": [
                        {
                            "id": t.get("id"),
                            "posted": t.get("posted"),
                            "amount": t.get("amount"),
                            "payee": t.get("payee") or t.get("description") or "",
                            "memo": t.get("memo") or "",
                            "pending": bool(t.get("pending")),
                            "transactedAt": t.get("transacted_at"),
                        }
                        for t in a.get("transactions", [])
                    ],
                }
                for a in data.get("accounts", [])
            ]
        }
        if data.get("errors"):
            out["bankErrors"] = data["errors"]
        return self._json(200, out)

    # ---------- rolling snapshots ----------
    def _snapshot(self):
        if not os.path.exists(self.data_file):
            return
        snaps = os.path.join(self.server.data_dir, "snapshots")
        os.makedirs(snaps, exist_ok=True)
        # Never overwrite an existing snapshot: a clock tick is not guaranteed to
        # be unique (two saves in one second used to share a name).
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = os.path.join(snaps, "ledger-%s.json" % stamp)
        n = 1
        while os.path.exists(target):
            target = os.path.join(snaps, "ledger-%s-%d.json" % (stamp, n))
            n += 1
        shutil.copy2(self.data_file, target)
        keep = sorted(os.listdir(snaps))
        for old in keep[:-SNAPSHOTS]:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(snaps, old))


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_dir = (
        script_dir
        if (os.name == "nt" or (not os.path.exists("/srv/ledger") and os.path.exists(os.path.join(script_dir, "register.html"))))
        else "/srv/ledger"
    )
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--dir",
        default=default_dir,
        help="holds ledger.json, snapshots/, and optional simplefin-access-url",
    )
    ap.add_argument(
        "--app-dir",
        default=script_dir,
        help="fallback folder for register.html and retirement.html if not in --dir",
    )
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--host", default="0.0.0.0", help="use 0.0.0.0 for LAN access")
    args = ap.parse_args()

    os.makedirs(args.dir, exist_ok=True)
    os.makedirs(os.path.join(args.dir, "snapshots"), exist_ok=True)

    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.data_dir = os.path.abspath(args.dir)
    httpd.app_dir = os.path.abspath(args.app_dir)
    print(
        "Cashline server on http://%s:%d  (data: %s)"
        % (args.host, args.port, httpd.data_dir)
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
