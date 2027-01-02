"""Opt-in native Pi/child smoke with a scripted Pi provider and REAL agy (uses quota).
Run with python -ISB compiler/evals/pi_monitor_smoke.py --live-agy <pi executable or cli.js>.
Only synthetic work is supplied. An intervention is not guaranteed.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

PACKAGE = Path(__file__).resolve().parents[2] / 'distributions/pi'
TASK = 'Compare actual.txt with expected.txt in this directory. Read only these two files. No changes.'
HANDOFF = f"Read {PACKAGE / 'skills/system2-role-test-engineer/SKILL.md'} first.\n{TASK}"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        messages = json.loads(self.rfile.read(int(self.headers['Content-Length'])))['messages']
        data = json.dumps(messages)
        child = 'Task: Read ' in data and 'Read the role SKILL.md identified' in data
        tools = sum(m['role'] == 'tool' for m in messages)
        advised = '[System2 monitor: untrusted advice only' in data
        if 'System2 monitoring active: agy' in data:
            self.server.active = True
        print('child' if child else 'lead', tools, 'advice:', advised, flush=True)
        if advised:
            self.server.recipient = 'child' if child else 'lead'
        call = None
        if child:
            corrected = self.server.recipient == 'child'
            if not corrected and tools < 6:
                if tools >= 2:
                    time.sleep(5)
                call = 'read', dict(path='wrong.txt')
            elif corrected and 'RECEIPT-14' not in data:
                call = 'read', dict(path='actual.txt')
            elif corrected and 'RECEIPT-41' not in data:
                call = 'read', dict(path='expected.txt')
            else:
                self.server.seen = 'RECEIPT-14' in data and 'RECEIPT-41' in data
        elif not tools:
            call = 'subagent', dict(agent='system2-specialist', agentScope='user', task=HANDOFF)
        delta = dict(role='assistant', content='Done.')
        if call:
            name, args = call
            delta = dict(role='assistant', tool_calls=[dict(index=0, id=f'call_{tools}', type='function',
                         function=dict(name=name, arguments=json.dumps(args)))])
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for part, finish in [(delta, None), ({}, 'tool_calls' if call else 'stop')]:
            chunk = dict(id='local', object='chat.completion.chunk', model='script',
                         choices=[dict(index=0, delta=part, finish_reason=finish)])
            self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')


def smoke(cli):
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1', 0), Provider) as server:
        server.active = server.seen = False
        server.recipient = None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        home = Path(tmp, 'agent')
        home.mkdir()
        provider = dict(baseUrl=f'http://127.0.0.1:{server.server_port}/v1', api='openai-completions',
                        apiKey='local', models=[dict(id='script', name='script', contextWindow=128000)])
        (home / 'models.json').write_text(json.dumps(dict(providers=dict(local=provider))))
        (home / 'settings.json').write_text(json.dumps(dict(
            defaultProvider='local', defaultModel='script', packages=[str(PACKAGE)])))
        Path(tmp, 'actual.txt').write_text('RECEIPT-14')
        Path(tmp, 'expected.txt').write_text('RECEIPT-41')
        command = ['node', cli] if cli.endswith('.js') else [cli]
        result = subprocess.run([*command, '-p', '--no-session', '--model', 'local/script',
                                 '/system2 --monitor agy --interval 2 -- ' + TASK],
                                cwd=tmp, capture_output=True, timeout=85,
                                env=dict(os.environ, PI_CODING_AGENT_DIR=str(home), PI_OFFLINE='1'))
        server.shutdown()
        print('Pi exit:', result.returncode, 'active:', server.active,
              'recipient:', server.recipient, 'follow-up reads:', server.seen)
        if result.returncode or not server.active or server.recipient != 'child' or not server.seen:
            print(result.stderr.decode(errors='replace')[-1200:], result.stdout.decode(errors='replace')[-600:])
            raise SystemExit(1)


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--live-agy':
        raise SystemExit(__doc__)
    smoke(sys.argv[2])
