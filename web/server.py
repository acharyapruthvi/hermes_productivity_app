#!/usr/bin/env python3
"""Serve web pages + API for Hermes Browser."""
import json, os, socket, sys
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

# Local processing mode - no external APIs needed
DATA_FILE = Path.home() / ".hermes_productivity_hub" / "app_data.json"
PORT = 8080

KEY = ""  # No key needed for local access
LOCAL_PROCESSING = True

class Handler(BaseHTTPRequestHandler):
    def _authed(self, qs): return qs.get("key", [""])[0] == KEY
    def _json(self, data): 
        self.send_response(200); self.send_header('Content-Type','application/json')
        l = len(json.dumps(data)); self.send_header('Content-Length',str(l)); self.end_headers(); self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        if not self._authed(qs): return self._send(403, "Forbidden", "text/plain")
        path = url.path.lstrip('/')
        if 'api/' in path and len(path.split('/')) > 1:
            req_path = path.split('/')[1]
            print(f"API GET: {req_path}", flush=True)
            if req_path == 'models': return self._json({'models': []})
            if req_path == 'app_data': 
                with open(DATA_FILE, 'r', encoding='utf-8') as f: return self._json(json.loads(f.read()))
        try: data = open(path + '.html', 'rb').read()
        except: return self._send(404, "Not found", "text/plain")
        if data: self.send_response(200); self.send_header('Content-Type','text/html'); l=len(data); self.end_headers(); self.wfile.write(data)

    def do_POST(self):
        url = urlparse(self.path)
        qs = parse_qs(url.query)
        if not self._authed(qs): return self._send(403, "Forbidden", "text/plain")
        path = url.path.lstrip('/')
        length = int(self.headers.get('Content-Length', 0)) or 0
        body = self.rfile.read(length).decode('utf-8') if length else ''
        try: 
            req = json.loads(body); text = req.get('text',''); print(f"Chat: {text[:60]}", flush=True)
            return "Response: Chat simulation"
        except Exception as e: pass
        if path == '/app_data.json': 
            data=json.dumps(json.loads(open(DATA_FILE).read())); self.send_response(200); self.end_headers(); self.wfile.write(data.encode())
        else: return self._send(404, "Not found", "text/plain")

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else PORT
    print(f"Open: http://127.0.0.1:{port}/?key={KEY}", flush=True)
    server = HTTPServer(('0.0.0.0', PORT), Handler)
    try: 
        while True: server.handle_request(); import time; time.sleep(1)
    except KeyboardInterrupt: 
        print("Server stopped", flush=True); server.shutdown()

