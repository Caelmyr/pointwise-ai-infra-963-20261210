"""A synchronous JSON worker API with form-free loopback inspection."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from .ops import invoke
from .storage import Problem

NUMERIC_QUERY = {'at', 'tick', 'gpu_rows', 'starts', 'ends', 'from', 'until', 'limit', 'max_choices'}


def payload_from_query(query):
    out = {}
    for key, values in parse_qs(query, keep_blank_values=True).items():
        if len(values) != 1:
            raise Problem(f'{key} needs exactly one value')
        if key in NUMERIC_QUERY:
            try:
                out[key] = int(values[0])
            except ValueError as error:
                raise Problem(f'{key} must be an integer') from error
        else:
            out[key] = values[0]
    return out


def server(store, host, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, pattern, *args):
            pass

        def send_json(self, status, document):
            body = json.dumps(document, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def respond(self, write=False):
            url = urlsplit(self.path)
            if url.path in ('/health', '/healthz') and not write:
                self.send_json(200, {'status': 'ok', 'service': 'pagehold'})
                return
            path = url.path.strip('/').split('/')
            if len(path) != 2 or path[0] != 'arena':
                self.send_json(404, {'error': 'unknown path'})
                return
            try:
                if write:
                    size = int(self.headers.get('Content-Length', '0'))
                    if not 0 < size <= 1_048_576:
                        raise Problem('JSON body must be 1 through 1048576 bytes')
                    payload = json.loads(self.rfile.read(size))
                else:
                    payload = payload_from_query(url.query)
                result = invoke(store, path[1], payload, 'write' if write else 'read')
            except (ValueError, UnicodeError) as err:
                self.send_json(400, {'error': str(err)})
            else:
                self.send_json(200, result)

        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond(write=True)

    return ThreadingHTTPServer((host, port), Handler)
