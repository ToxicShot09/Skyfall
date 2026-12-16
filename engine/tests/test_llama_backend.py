"""The llama.cpp backend against a stand-in server. No model weights needed."""

import base64
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
from PIL import Image

from skyfall_engine import llama_backend, llama_runtime
from skyfall_engine.llama_backend import LlamaPolicy, LlamaServer, pick_files, reply_grammar, split_model_id
from skyfall_engine.policy import HoloPolicy, make_policy

FRAME = Image.new("RGB", (64, 40), "white")


@pytest.fixture
def policy(monkeypatch):
    # `python -m fake_llama_server ...` has the same shape as `llama-server -m model.gguf ...`.
    monkeypatch.setattr(llama_runtime, "find", lambda: Path(sys.executable))
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parent))
    monkeypatch.setattr(llama_backend, "download", lambda model: (Path("fake_llama_server"), Path("mmproj.gguf")))
    pol = make_policy("someone/Holo-3.1-4B-GGUF:Q4_K_M")
    pol.load()
    yield pol
    pol.close()


def test_gguf_models_use_llama_cpp_and_others_mlx():
    assert isinstance(make_policy("a/b-GGUF:Q4_K_M"), LlamaPolicy)
    assert type(make_policy("mlx-community/Holo-3.1-4B-4bit")) is HoloPolicy


def test_a_step_sends_the_screenshot_and_parses_the_reply(policy):
    seen = []
    policy.reset("open Notes")
    out = policy.step(FRAME, on_first_token=lambda: seen.append("first"), on_action=lambda a: seen.append(a.kind))
    assert (out.action.kind, out.action.text) == ("open_app", "Notes")
    assert seen == ["first", "open_app"]  # handed over as soon as the call was complete
    assert (out.cached_tokens, out.prompt_tokens, out.gen_tokens) == (2000, 2900, 6)

    server = policy._server.get("/requests")
    warm_up, step = server["requests"]
    # The head that is read at load is the start of every later prompt, or nothing would be reused.
    assert warm_up["n_predict"] == 1 and step["prompt"]["prompt_string"].startswith(warm_up["prompt"]["prompt_string"])
    assert step["prompt"]["prompt_string"].count(server["marker"]) == 1 and "<|image_pad|>" not in step["prompt"]["prompt_string"]
    sent = Image.open(io.BytesIO(base64.b64decode(step["prompt"]["multimodal_data"][0])))
    assert sent.size == FRAME.size and "grammar" in step and step["temperature"] == 0.0
    assert "--mmproj" in server["argv"] and policy._server.key not in server["argv"]  # the key is not on the command line


def test_the_next_step_carries_only_the_newest_screenshot(policy):
    policy.reset("open Notes")
    policy.step(FRAME)
    policy.record_result("Opened Notes.")
    policy.step(FRAME)
    last = policy._server.get("/requests")["requests"][-1]["prompt"]
    assert len(last["multimodal_data"]) == 1 and "[screenshot evicted]" in last["prompt_string"]


def test_hanging_up_stops_the_model(policy):
    events = policy._server.complete({"prompt": {"prompt_string": "endless"}})
    next(events)
    events.close()
    for _ in range(100):
        if policy._server.get("/requests")["dropped"]:
            return
        time.sleep(0.05)
    pytest.fail("the server kept generating after the client closed the stream")


def test_close_ends_the_server_process(policy):
    process = policy._server._process
    policy.close()
    assert process.poll() is not None


def test_a_server_that_dies_while_loading_is_reported(monkeypatch):
    monkeypatch.setattr(llama_runtime, "find", lambda: Path(sys.executable))
    with pytest.raises(RuntimeError, match="stopped while loading"):
        LlamaServer(Path("no_such_module_here"), Path("x")).start()


def test_engine_takes_the_model_server_down_when_the_host_goes_away(tmp_path):
    """Closing the engine's standard input must end both processes, or several GB stay in memory."""
    code = (
        "import sys, pathlib\n"
        "from skyfall_engine import llama_backend, llama_runtime, server\n"
        "llama_runtime.find = lambda: pathlib.Path(sys.executable)\n"
        "llama_backend.download = lambda m: (pathlib.Path('fake_llama_server'), pathlib.Path('x'))\n"
        "start = llama_backend.LlamaServer.start\n"
        "def started(self):\n"
        "    start(self); print('pid', self._process.pid, self.port, flush=True)\n"
        "llama_backend.LlamaServer.start = started\n"
        "sys.argv = ['server', '--port', '18790', '--model', 'a/b-GGUF', '--voice-model', '', '--metrics-dir', '', '--exit-with-parent']\n"
        "server.main()\n"
    )
    env = os.environ | {"SKYFALL_TOKEN": "t" * 32, "PYTHONPATH": str(Path(__file__).parent)}
    engine = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env, cwd=tmp_path)
    try:
        port = next(int(line.split()[2]) for line in engine.stdout if line.startswith("pid"))
        engine.stdin.close()
        assert engine.wait(10) == 0
        import socket

        for _ in range(50):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) != 0:
                    return
            time.sleep(0.1)
        pytest.fail("the model server outlived the engine")
    finally:
        engine.kill()


def test_model_ids_and_files():
    assert split_model_id("a/b-GGUF") == ("a/b-GGUF", "Q4_K_M") and split_model_id("a/b:Q6_K") == ("a/b", "Q6_K")
    names = ["README.md", "H.Q4_K_M.gguf", "H.Q4_K_S.gguf", "H.f16.gguf", "H.mmproj-Q8_0.gguf", "H.mmproj-bf16.gguf", "H.mmproj-f16.gguf"]
    assert pick_files(names, "Q4_K_M") == ("H.Q4_K_M.gguf", "H.mmproj-f16.gguf")
    with pytest.raises(FileNotFoundError):
        pick_files(["H.Q4_K_M.gguf"], "Q4_K_M")  # no vision file: the model could not see


def test_grammar_allows_a_sentence_then_a_call_and_caps_rambling():
    # The same rule as a regular expression, to check what it lets through.
    grammar = reply_grammar(5)
    assert '"<tool_call>\\n<function="' in grammar and "{0,20}" in grammar
    reason = re.search(r"reason ::= (.*)\n", grammar).group(1).replace(" [ \\n]", "[ \\n]").replace("} (", "}(").replace("} [", "}[").replace("] [", "][")
    rule = re.compile(reason + r"<tool_call>\n<function=.*", re.S)
    call = "<tool_call>\n<function=key>"
    assert rule.fullmatch(call) and rule.fullmatch("Open Notes.\n\n" + call)
    assert rule.fullmatch("a" * 30 + ".\n" + call)  # past the limit, but the sentence was finished
    assert not rule.fullmatch("a" * 30 + call)  # past the limit and cut mid-sentence
    assert not rule.fullmatch("a" * 60 + "." + call) and not rule.fullmatch("Just talking.")


# --- installing llama.cpp ------------------------------------------------------------


def test_every_supported_computer_has_a_checksummed_build():
    for system, machine in [("win32", "AMD64"), ("win32", "ARM64"), ("linux", "x86_64"), ("linux", "aarch64"), ("darwin", "arm64")]:
        name, digest = llama_runtime.asset(system, machine)
        assert llama_runtime.BUILD in name and re.fullmatch(r"[0-9a-f]{64}", digest)
    with pytest.raises(llama_runtime.RuntimeMissing):
        llama_runtime.asset("linux", "riscv64")


def _archive(tmp_path) -> bytes:
    program = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as t:
        info = tarfile.TarInfo(f"llama-x/{program}")
        info.size = 2
        t.addfile(info, io.BytesIO(b"hi"))
    return buffer.getvalue()


def test_install_checks_the_download_and_is_repeatable(tmp_path, monkeypatch):
    data = _archive(tmp_path)
    monkeypatch.setattr(llama_runtime, "data_dir", lambda: tmp_path)
    monkeypatch.delenv("SKYFALL_LLAMA_SERVER", raising=False)

    def fetch(url, to):
        to.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(llama_runtime, "_download", fetch)
    monkeypatch.setattr(llama_runtime, "asset", lambda: ("x.tar.gz", "0" * 64))
    with pytest.raises(RuntimeError, match="checksum"):
        llama_runtime.install()
    with pytest.raises(llama_runtime.RuntimeMissing):
        llama_runtime.find()  # nothing is left behind after a bad download

    monkeypatch.setattr(llama_runtime, "asset", lambda: ("x.tar.gz", hashlib.sha256(data).hexdigest()))
    installed = llama_runtime.install()
    assert installed.is_file() and llama_runtime.find() == installed == llama_runtime.install()
