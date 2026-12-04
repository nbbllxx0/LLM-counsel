"""Local tool-catalog inspection. The fake endpoint never forwards requests."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading

from runtime import ROOT, SLOTS, call_environment, codex_command, prepare_codex_catalog

seen = []


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        seen.append({'route': self.path, 'model': data.get('model'),
                     'tools': [x.get('name', x.get('type')) for x in data.get('tools', [])],
                     'additional_tools': [t.get('name', t.get('type')) for x in data.get('input', [])
                                          if x.get('type') == 'additional_tools' for t in x.get('tools', [])],
                     'input_shapes': [(i.get('type'), i.get('role')) for i in data.get('input', [])],
                     'authorization_digest': hashlib.sha256(self.headers.get('Authorization', '').encode()).hexdigest(),
                     'body_keys': sorted(data), 'marker': 'SESSION_TEST_123' in json.dumps(data)})
        self.send_response(400)
        self.end_headers()

    def log_message(self, *_args):
        pass


root = ROOT / '.isolated'
root.mkdir(exist_ok=True)
environment = dict(call_environment(), BENCH_PROBE_SECRET='inert_probe_credential')
server = ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
threading.Thread(target=server.serve_forever, daemon=True).start()
flags = ['-c', 'model_provider="isolated_probe"', '-c', 'model_providers.isolated_probe.name="isolated_probe"',
         '-c', f'model_providers.isolated_probe.base_url="http://127.0.0.1:{server.server_port}"',
         '-c', 'model_providers.isolated_probe.env_key="BENCH_PROBE_SECRET"',
         '-c', 'model_providers.isolated_probe.wire_api="responses"',
         '-c', 'model_providers.isolated_probe.request_max_retries=0']
with TemporaryDirectory(prefix='catalog-check-', dir=root) as scratch:
    directory = Path(scratch) / 'packet'
    directory.mkdir()
    prepare_codex_catalog(directory.parent)
    for slot in ('S', 'Astra', 'Terra'):
        _, model, effort, _ = SLOTS[slot]
        command = codex_command(model, effort, directory.parent)
        start = len(seen)
        subprocess.run([*command[:-1], *flags, command[-1]], input='SESSION_TEST_123',
                       cwd=directory, env=environment, capture_output=True, encoding='utf-8', timeout=90)
        observed = seen[start:]
        assert observed and all(row['model'] == model and row['tools'] == []
                                and row['additional_tools'] == [] and row['marker'] for row in observed), observed
        print(f'{model}: captured an isolated tool-free request', flush=True)
print(json.dumps(seen))
