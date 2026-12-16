"""A stand-in for llama-server: the same command line, endpoints and event stream, with scripted replies.

Started by test_llama_backend.py as `python -m fake_llama_server --mmproj ...`.
Requests it received are served back on GET /requests.
"""

import json
import os
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPLY = ["Open ", "Notes.", "\n\n", "<tool_call>", "\n<function=open_app>\n<parameter=name>\nNotes\n</parameter>\n</function>\n", "</tool_call>"]
TEMPLATE = (
    "{%- if tools %}<|im_start|>system\n{% for t in tools %}{{ t | tojson }}\n{% endfor %}{{ messages[0].content }}<|im_end|>\n{% endif %}"
    "{%- for m in messages[1:] %}<|im_start|>{{ m.role }}\n"
    "{% if m.content is string %}{{ m.content }}{% else %}{% for c in m.content %}"
    "{{ '<|vision_start|><|image_pad|><|vision_end|>' if c.type == 'image' else c.text }}{% endfor %}{% endif %}<|im_end|>\n{% endfor %}"
    "{%- if add_generation_prompt %}<|im_start|>assistant\n{% endif %}"
)
requests, dropped = [], []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _json(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":  # no key needed, as on the real server
            return self._json(200, {"status": "ok"})
        if self.headers.get("Authorization") != f"Bearer {os.environ['LLAMA_API_KEY']}":
            return self._json(401, {"error": {"message": "Invalid API Key"}})
        if self.path == "/props":
            return self._json(200, {"chat_template": TEMPLATE})
        return self._json(200, {"requests": requests, "dropped": dropped, "argv": sys.argv[1:], "marker": os.environ["LLAMA_MEDIA_MARKER"]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        requests.append(body)
        if "multimodal_data" in body["prompt"]:
            if body["prompt"]["prompt_string"].count(os.environ["LLAMA_MEDIA_MARKER"]) != len(body["prompt"]["multimodal_data"]):
                return self._json(400, {"error": {"message": "number of media markers does not match"}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            self._event(content="", stop=False)  # headers only, before the first token
            self.wfile.write(b": keep-alive\n\n")
            for i, piece in enumerate(REPLY, 1):
                self._event(content=piece, stop=False, timings={"cache_n": 2000, "prompt_n": 900, "predicted_n": i})
            for _ in range(200 if "endless" in body["prompt"]["prompt_string"] else 0):
                self._event(content="x", stop=False)
                time.sleep(0.02)
            self._event(content="", stop=True, timings={"cache_n": 2000, "prompt_n": 900, "predicted_n": len(REPLY)})
        except OSError:
            dropped.append(len(requests))  # the client hung up, which is how it stops the model

    def _event(self, **fields):
        self.wfile.write(f"data: {json.dumps(fields)}\n\n".encode())
        self.wfile.flush()


class Server(ThreadingHTTPServer):
    def server_bind(self):
        # The standard version looks up this computer's full name, which can take seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1])
    Server(("127.0.0.1", port), Handler).serve_forever()
