"""Local mode - run the exact Lambda handler without an AWS account.

Backends (where S3/DynamoDB live):
  --backend moto        in-process moto server (default; needs no Docker)
  --backend endpoint    any AWS-compatible endpoint at --endpoint (moto or LocalStack via docker compose)
Invocation (how the handler runs):
  --invoke inprocess    import app/handler.py directly (default)
  --invoke container    forward each request to the Lambda container image via the Runtime
                        Interface Emulator (docker compose up lambda) at --lambda-url
Serves an API-Gateway-like HTTP API on http://127.0.0.1:PORT  (/health, /score, /predictions/<id>)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "local"))


def make_event(method: str, path: str, body: str | None) -> dict:
    return {"version": "2.0", "rawPath": path, "routeKey": f"{method} {path}",
            "requestContext": {"http": {"method": method, "path": path}},
            "headers": {"content-type": "application/json"}, "body": body, "isBase64Encoded": False}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--backend", choices=["moto", "endpoint"], default="moto")
    ap.add_argument("--endpoint", default="http://127.0.0.1:5000", help="S3/DynamoDB endpoint for --backend endpoint")
    ap.add_argument("--invoke", choices=["inprocess", "container"], default="inprocess")
    ap.add_argument("--lambda-url", default="http://127.0.0.1:9000/2015-03-31/functions/function/invocations")
    args = ap.parse_args()

    os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-west-2")
    if args.backend == "moto":
        from moto.server import ThreadedMotoServer
        server = ThreadedMotoServer(ip_address="127.0.0.1", port=5005)
        server.start()
        endpoint = "http://127.0.0.1:5005"
    else:
        endpoint = args.endpoint
    os.environ["AWS_ENDPOINT_URL"] = endpoint  # boto3 >= 1.28 honours this for every client

    from bootstrap import bootstrap
    names = bootstrap(endpoint)
    os.environ.update(names)
    print(f"[local] backend={args.backend} endpoint={endpoint} invoke={args.invoke} resources={names}")

    if args.invoke == "inprocess":
        sys.path.insert(0, str(ROOT / "app"))
        import handler

        def invoke(evt):
            return handler.lambda_handler(evt, None)
    else:
        print("[local] container mode: start the image with the same env vars, e.g. `docker compose up lambda`")

        def invoke(evt):
            req = urllib.request.Request(args.lambda_url, data=json.dumps(evt).encode(), method="POST")
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            import socket
            self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # avoid Nagle/delayed-ACK stalls

        def _do(self, method):
            n = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(n).decode() if n else None
            out = invoke(make_event(method, self.path, body))
            data = (out.get("body") or "").encode()
            self.send_response(out.get("statusCode", 500))
            for k, v in (out.get("headers") or {}).items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._do("GET")

        def do_POST(self):
            self._do("POST")

        def log_message(self, *a):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), H)
    print(f"[local] serving on http://127.0.0.1:{args.port}  (Ctrl-C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
