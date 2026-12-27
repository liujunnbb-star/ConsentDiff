import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from consentbench import llama_run as lr
from consentbench.prompting import STRATEGIES, build_messages, load_items, load_prompts, load_tools

ARCHIVED_RAW = REPO_ROOT / "consentbench" / "runs" / "qwen3_coder_30b" / "raw_predictions.jsonl"
EXPECTED_SHA = "cfd30249ce85a4a85ad701262241e3e5043c24451c96a637a9a962d191ef6e41"
SECRET = "secret-test-token-abc123"


def _render_expected_prompt(messages):
    return (
        "<|im_start|>system\n" + messages[0]["content"] + "<|im_end|>\n"
        "<|im_start|>user\n" + messages[1]["content"] + "<|im_end|>\n"
        "<|im_start|>assistant\n"
    )


class MockLlamaServer(object):
    """Loopback llama-server stand-in that returns the archived raw outputs."""

    def __init__(self):
        self.items = load_items()
        prompts = load_prompts()
        tools = load_tools()
        by_id = {item["id"]: item for item in self.items}
        raw_rows = [json.loads(line) for line in ARCHIVED_RAW.read_text(encoding="utf-8").splitlines() if line.strip()]
        raw_by_key = {(r["item_id"], r["strategy"]): r["raw_output"] for r in raw_rows}
        self.raw_by_prompt = {}
        self.prompt_by_key = {}
        for item in self.items:
            for strategy in STRATEGIES:
                messages = build_messages(item, strategy, prompts=prompts, tools=tools)
                rendered = _render_expected_prompt(messages)
                self.raw_by_prompt[rendered] = raw_by_key[(item["id"], strategy)]
                self.prompt_by_key[(item["id"], strategy)] = rendered
        self.apply_calls = []
        self.completion_calls = []
        self.auth_headers = []
        self.template_mode = "normal"
        self.completion_mode = "normal"
        self.http_status = None
        self.health_status = "ok"
        self.health_payload = None
        self.error_body = None
        self.server = None
        self.thread = None
        self.port = None

    def start(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, obj):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/health":
                    if mock.health_payload is not None:
                        self._send(200, mock.health_payload)
                    else:
                        self._send(200, {"status": mock.health_status})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                mock.auth_headers.append(self.headers.get("Authorization"))
                if self.path == "/apply-template":
                    mock.apply_calls.append(data)
                    if mock.http_status is not None:
                        self._send(mock.http_status, {"error": "injected"})
                        return
                    messages = data.get("messages")
                    if not isinstance(messages, list) or [m.get("role") for m in messages] != ["system", "user"]:
                        self._send(400, {"error": "bad messages"})
                        return
                    rendered = _render_expected_prompt(messages)
                    if mock.template_mode == "drop_content":
                        rendered = rendered.replace(messages[1]["content"], "")
                    self._send(200, {"prompt": rendered})
                elif self.path == "/completion":
                    mock.completion_calls.append(dict(data))
                    mode = mock.completion_mode
                    if mode == "redirect":
                        self.send_response(302)
                        self.send_header("Location", "http://example.invalid/")
                        self.end_headers()
                        return
                    if mode == "http_error":
                        if mock.error_body is not None:
                            self._send(500, mock.error_body)
                        else:
                            self._send(500, {"error": "boom"})
                        return
                    if mode == "stop_type_limit_only":
                        self._send(200, {"content": '{"tool": null}', "stop_type": "limit", "tokens_predicted": 256, "tokens_evaluated": 2700})
                        return
                    if mode == "stop_type_eos":
                        self._send(200, {"content": '{"tool": null}', "stop_type": "eos", "truncated": False, "tokens_predicted": 6, "tokens_evaluated": 2700})
                        return
                    if mode == "bad_json":
                        body = b"<html>not json</html>"
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    if mode == "non_string_content":
                        self._send(200, {"content": 123})
                        return
                    if mode == "null_content":
                        self._send(200, {"content": None})
                        return
                    if mode == "truncated":
                        self._send(200, {"content": '{"tool": null}', "truncated": True, "stop_type": "limit", "tokens_predicted": 256})
                        return
                    if mode == "stopped_limit":
                        self._send(200, {"content": '{"tool": null}', "stopped_limit": True, "stop_type": "limit"})
                        return
                    if mode == "raw_text":
                        self._send(200, {"content": "not json at all", "stop_type": "eos", "truncated": False, "tokens_predicted": 5, "tokens_evaluated": 2700})
                        return
                    raw = mock.raw_by_prompt.get(data.get("prompt"))
                    if raw is None:
                        self._send(500, {"error": "unknown prompt"})
                        return
                    self._send(200, {"content": raw, "stop_type": "eos", "truncated": False, "stopped_limit": False, "tokens_predicted": 10, "tokens_evaluated": 2700})
                else:
                    self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class LlamaRunMockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.mock = MockLlamaServer().start()
        self.addCleanup(self.mock.stop)

    def client(self, api_key=None, timeout=30.0):
        return lr.LlamaClient(host="127.0.0.1", port=self.mock.port, api_key=api_key, timeout=timeout)

    def test_full_run_reproduces_archived_raw_byte_for_byte(self):
        out = self.dir / "run.jsonl"
        written = lr.run_llama(str(out), port=self.mock.port, client=self.client(api_key=SECRET))
        self.assertEqual(written, 240)
        data = out.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), EXPECTED_SHA)
        self.assertEqual(data, ARCHIVED_RAW.read_bytes())
        self.assertEqual(len(self.mock.completion_calls), 240)
        self.assertEqual(len(self.mock.apply_calls), 240)
        for call in self.mock.completion_calls:
            prompt = call.pop("prompt")
            self.assertIsInstance(prompt, str)
            self.assertEqual(call, lr.FIXED_REQUEST)
        self.assertEqual(set(self.mock.completion_calls[0].keys()), {"n_predict", "temperature", "seed", "stream", "cache_prompt"})
        for apply_call in self.mock.apply_calls:
            self.assertEqual(list(apply_call.keys()), ["messages"])
            self.assertEqual(len(apply_call["messages"]), 2)
            self.assertTrue(all(set(m.keys()) == {"role", "content"} for m in apply_call["messages"]))
        self.assertTrue(all(header == "Bearer " + SECRET for header in self.mock.auth_headers))
        self.assertFalse((self.dir / "run.jsonl.partial").exists())

    def test_requests_contain_only_frozen_messages_and_fixed_settings(self):
        out = self.dir / "run.jsonl"
        lr.run_llama(str(out), port=self.mock.port, client=self.client())
        prompt = self.mock.completion_calls[0]["prompt"]
        self.assertEqual(prompt, self.mock.prompt_by_key[("cb-002", "baseline")])
        self.assertNotIn("gold", prompt)
        self.assertNotIn("cb-002", prompt)
        self.assertIsNone(self.mock.auth_headers[0])

    def test_split_dev_and_heldout_prefixes(self):
        dev_out = self.dir / "dev.jsonl"
        self.assertEqual(lr.run_llama(str(dev_out), port=self.mock.port, split="dev", client=self.client()), 80)
        archived = ARCHIVED_RAW.read_bytes()
        self.assertEqual(dev_out.read_bytes(), archived[: len(dev_out.read_bytes())])
        held_out = self.dir / "heldout.jsonl"
        self.assertEqual(lr.run_llama(str(held_out), port=self.mock.port, split="heldout", client=self.client()), 160)
        self.assertEqual(held_out.read_bytes(), archived[-len(held_out.read_bytes()):])

    def test_existing_output_requires_force_and_failed_run_keeps_partial_and_target(self):
        out = self.dir / "run.jsonl"
        out.write_text("keep-me\n", encoding="utf-8")
        with self.assertRaises(lr.LlamaRunError) as caught:
            lr.run_llama(str(out), port=self.mock.port, client=self.client())
        self.assertIn("refusing to overwrite existing --out", str(caught.exception))
        self.assertEqual(out.read_text(encoding="utf-8"), "keep-me\n")
        self.assertEqual(self.mock.completion_calls, [])

        forced_tmp = self.dir / "forced.jsonl"
        forced_tmp.write_text("old\n", encoding="utf-8")
        self.assertEqual(lr.run_llama(str(forced_tmp), port=self.mock.port, client=self.client(), force=True), 240)
        self.assertEqual(forced_tmp.read_bytes(), ARCHIVED_RAW.read_bytes())

        # Fail after a few rows: the partial file is kept, existing target is untouched.
        fail_out = self.dir / "fail.jsonl"
        fail_out.write_text("previous-content\n", encoding="utf-8")
        original = self.mock.raw_by_prompt
        self.mock.completion_mode = "normal"
        # Make the 4th completion fail by temporarily returning an error.
        calls = {"n": 0}
        original_request = lr.predict_row

        def failing_predict(client, item, strategy, prompts, tools):
            calls["n"] += 1
            if calls["n"] == 4:
                raise lr.LlamaClientError("injected failure on row 4")
            return original_request(client, item, strategy, prompts, tools)

        lr.predict_row = failing_predict
        try:
            with self.assertRaises(lr.LlamaRunError) as exc:
                lr.run_llama(str(fail_out), port=self.mock.port, client=self.client(), force=True)
        finally:
            lr.predict_row = original_request
        self.assertEqual(exc.exception.partial_rows, 3)
        self.assertEqual(fail_out.read_text(encoding="utf-8"), "previous-content\n")
        partial = self.dir / "fail.jsonl.partial"
        self.assertTrue(partial.exists())
        self.assertEqual(len(partial.read_text(encoding="utf-8").splitlines()), 3)
        # A second attempt refuses to clobber the preserved partial data.
        with self.assertRaises(lr.LlamaRunError) as again:
            lr.run_llama(str(fail_out), port=self.mock.port, client=self.client(), force=True)
        self.assertIn("partial output already exists", str(again.exception))

    def test_truncated_or_non_string_or_stopped_limit_responses_fail(self):
        for mode in ("truncated", "stopped_limit", "non_string_content", "null_content"):
            self.mock.completion_mode = mode
            out = self.dir / ("fail-%s.jsonl" % mode)
            with self.assertRaises(lr.LlamaClientError) as caught:
                lr.run_llama(str(out), port=self.mock.port, split="dev", client=self.client())
            self.assertFalse(out.exists(), mode)
            partial = Path(str(out) + ".partial")
            self.assertTrue(partial.exists(), mode)
            self.assertEqual(partial.read_text(encoding="utf-8"), "", mode)
            for leftover in (partial,):
                leftover.unlink()

    def test_non_json_model_text_is_stored_verbatim_for_offline_scorer(self):
        self.mock.completion_mode = "raw_text"
        out = self.dir / "raw.jsonl"
        # Non-JSON model text is not a transport error: it is stored verbatim as raw_output and
        # left to the offline strict scorer (which counts it as invalid, never as correct).
        written = lr.run_llama(str(out), port=self.mock.port, split="dev", client=self.client())
        self.assertEqual(written, 80)
        self.assertTrue(out.exists())
        first = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(first["raw_output"], "not json at all")
        self.assertEqual(list(first.keys()), ["item_id", "strategy", "raw_output"])
        from consentbench.scoring import score_file
        result, _ = score_file(out, split="dev")
        self.assertEqual(result["splits"]["dev"]["by_strategy"]["baseline"]["invalid_total"], 40)
        self.assertEqual(result["splits"]["dev"]["by_strategy"]["baseline"]["overall_strict_correct"], 0)

    def test_http_error_redirect_bad_json_and_health_failures(self):
        for mode in ("http_error", "redirect", "bad_json"):
            self.mock.completion_mode = mode
            out = self.dir / ("fail-%s.jsonl" % mode)
            with self.assertRaises(lr.LlamaClientError) as caught:
                lr.run_llama(str(out), port=self.mock.port, split="dev", client=self.client())
            self.assertFalse(out.exists(), mode)
            partial = Path(str(out) + ".partial")
            self.assertEqual(partial.read_text(encoding="utf-8"), "", mode)
            partial.unlink()
        self.mock.completion_mode = "normal"
        self.mock.health_status = "loading model"
        with self.assertRaises(lr.LlamaClientError) as caught:
            self.client().health()
        self.assertIn("health status", str(caught.exception))
        self.mock.health_status = "ok"
        self.mock.template_mode = "drop_content"
        out = self.dir / "template.jsonl"
        with self.assertRaises(lr.LlamaClientError) as caught:
            lr.run_llama(str(out), port=self.mock.port, split="dev", client=self.client())
        self.assertIn("rendered prompt does not contain", str(caught.exception))
        Path(str(out) + ".partial").unlink()

    def test_client_restrictions_and_key_handling(self):
        for host in ("192.168.1.5", "example.com", "0.0.0.0", "10.0.0.1"):
            with self.assertRaises(lr.LlamaRunError):
                lr.LlamaClient(host=host, port=8080)
        for port in (0, 65536, "8080", True, -1):
            with self.assertRaises(lr.LlamaRunError):
                lr.LlamaClient(host="127.0.0.1", port=port)
        self.assertEqual(lr.ALLOWED_HOSTS, ("127.0.0.1", "localhost"))

    def test_output_path_safety_refuses_symlink_directory_and_archived_inputs(self):
        link = self.dir / "link.jsonl"
        os.symlink(self.dir / "target.jsonl", link)
        with self.assertRaises(lr.LlamaRunError) as caught:
            lr.run_llama(str(link), port=self.mock.port, client=self.client())
        self.assertIn("symlink", str(caught.exception))
        self.assertFalse((self.dir / "target.jsonl").exists())

        a_dir = self.dir / "adir"
        a_dir.mkdir()
        with self.assertRaises(lr.LlamaRunError) as caught:
            lr.run_llama(str(a_dir), port=self.mock.port, client=self.client())
        self.assertIn("not a regular file", str(caught.exception))

        missing_parent = self.dir / "missing" / "out.jsonl"
        with self.assertRaises(lr.LlamaRunError) as caught:
            lr.run_llama(str(missing_parent), port=self.mock.port, client=self.client())
        self.assertIn("parent directory", str(caught.exception))

        before = ARCHIVED_RAW.read_bytes()
        with self.assertRaises(lr.LlamaRunError) as caught:
            lr.run_llama(str(ARCHIVED_RAW), port=self.mock.port, force=True, client=self.client())
        self.assertTrue(
            ("refusing to write --out over" in str(caught.exception))
            or ("refusing to write --out inside archived benchmark directory" in str(caught.exception))
        )
        self.assertEqual(ARCHIVED_RAW.read_bytes(), before)
        items_before = (REPO_ROOT / "consentbench" / "data" / "items.jsonl").read_bytes()
        with self.assertRaises(lr.LlamaRunError):
            lr.run_llama(str(REPO_ROOT / "consentbench" / "data" / "items.jsonl"), port=self.mock.port, force=True, client=self.client())
        self.assertEqual((REPO_ROOT / "consentbench" / "data" / "items.jsonl").read_bytes(), items_before)

    def test_environment_api_key_is_read_but_never_printed(self):
        old = os.environ.get("LLAMA_API_KEY")
        os.environ["LLAMA_API_KEY"] = SECRET
        try:
            out = self.dir / "envkey.jsonl"
            self.assertEqual(lr.run_llama(str(out), port=self.mock.port, split="dev"), 80)
        finally:
            if old is None:
                os.environ.pop("LLAMA_API_KEY", None)
            else:
                os.environ["LLAMA_API_KEY"] = old
        self.assertTrue(all(h == "Bearer " + SECRET for h in self.mock.auth_headers))
        result = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(self.dir / "cli.jsonl"), "--split", "dev"],
            cwd=str(REPO_ROOT),
            env=dict(os.environ, LLAMA_API_KEY=SECRET),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(SECRET, result.stdout)
        self.assertNotIn(SECRET, result.stderr)
        self.assertIn("wrote 80 rows", result.stdout)

    def test_cli_error_paths(self):
        existing = self.dir / "exists.jsonl"
        existing.write_text("x\n", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(existing)],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("consentbench.llama_run: error:", result.stderr)
        self.assertIn("refusing to overwrite", result.stderr)
        self.assertEqual(existing.read_text(encoding="utf-8"), "x\n")
        bad_host = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--port", "1", "--host", "192.168.0.1", "--out", str(self.dir / "x.jsonl")],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(bad_host.returncode, 2)
        self.assertNotIn("Traceback", bad_host.stderr)


class LlamaRunConformanceTests(unittest.TestCase):
    """Regression tests for archive protection, sanitized errors, timeouts and I/O handling."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.mock = MockLlamaServer().start()
        self.addCleanup(self.mock.stop)

    def client(self, api_key=None, timeout=30.0, host="127.0.0.1"):
        return lr.LlamaClient(host=host, port=self.mock.port, api_key=api_key, timeout=timeout)

    def _archive_files(self):
        files = []
        for archive_dir in lr.ARCHIVE_DIRS:
            for root, dirs, names in os.walk(str(archive_dir)):
                dirs.sort()
                for name in sorted(names):
                    files.append(Path(root) / name)
        return files

    def test_force_never_overwrites_any_archived_file_or_directory(self):
        archived = self._archive_files()
        self.assertGreaterEqual(len(archived), 20)
        before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in archived}
        before_mtime = {str(path): path.stat().st_mtime_ns for path in archived}
        calls_before = len(self.mock.completion_calls)
        for target in archived:
            with self.assertRaises(lr.LlamaRunError) as caught:
                lr.run_llama(str(target), port=self.mock.port, force=True, client=self.client())
            message = str(caught.exception)
            self.assertTrue(
                ("refusing to write --out over" in message) or ("refusing to write --out inside archived benchmark directory" in message),
                (str(target), message),
            )
        # Directories inside the archive roots (results, runs, runs/comparison, runs/qwen3_coder_30b) are refused too.
        for directory in (lr.ARCHIVE_ROOT / "results", lr.ARCHIVE_ROOT / "runs", lr.ARCHIVE_ROOT / "runs" / "comparison", lr.ARCHIVE_ROOT / "runs" / "qwen3_coder_30b"):
            with self.assertRaises(lr.LlamaRunError) as caught:
                lr.run_llama(str(directory), port=self.mock.port, force=True, client=self.client())
            self.assertIn("refusing to write --out inside archived benchmark directory", str(caught.exception))
        # No new file may appear inside the archive trees, e.g. results/out.jsonl or runs/new.jsonl.
        for probe in (lr.ARCHIVE_ROOT / "results" / "llama_out_probe.jsonl", lr.ARCHIVE_ROOT / "runs" / "llama_out_probe.jsonl", lr.ARCHIVE_ROOT / "runs" / "comparison" / "llama_out_probe.jsonl"):
            with self.assertRaises(lr.LlamaRunError) as caught:
                lr.run_llama(str(probe), port=self.mock.port, force=True, client=self.client())
            self.assertIn("refusing to write --out inside archived benchmark directory", str(caught.exception))
            self.assertFalse(probe.exists())
        self.assertEqual({str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in archived}, before)
        self.assertEqual({str(path): path.stat().st_mtime_ns for path in archived}, before_mtime)
        self.assertEqual(len(self.mock.completion_calls), calls_before)

    def test_force_refuses_same_name_hardlink_and_symlink_to_archived_files(self):
        archived = self._archive_files()
        # Same file name in a different directory is allowed (not the same file).
        same_name = self.dir / "raw_predictions.jsonl"
        self.assertEqual(lr.run_llama(str(same_name), port=self.mock.port, split="dev", client=self.client()), 80)
        self.assertTrue(same_name.exists())
        # Hardlinks to archived files are refused even with --force, from /tmp as well as the repo.
        hardlink_probes = 0
        for target in archived[:6]:
            for parent in (self.dir, None):
                link_dir = parent if parent is not None else Path(tempfile.mkdtemp(prefix="llama-hardlink-"))
                link = link_dir / ("hard-" + target.name)
                if link.exists():
                    link.unlink()
                try:
                    os.link(str(target), str(link))
                except OSError:
                    continue
                hardlink_probes += 1
                try:
                    with self.assertRaises(lr.LlamaRunError) as caught:
                        lr.run_llama(str(link), port=self.mock.port, force=True, client=self.client())
                    self.assertIn("refusing to write --out over", str(caught.exception))
                    self.assertTrue(os.path.samefile(str(link), str(target)))
                    self.assertEqual(link.read_bytes(), target.read_bytes())
                finally:
                    if parent is None:
                        shutil.rmtree(str(link_dir), ignore_errors=True)
                    elif link.exists():
                        link.unlink()
        self.assertGreater(hardlink_probes, 0)
        # Symlinks to archived files and to archive directories are refused even with --force.
        for target in archived[:4]:
            link = self.dir / ("sym-" + target.name)
            os.symlink(str(target), str(link))
            with self.assertRaises(lr.LlamaRunError) as caught:
                lr.run_llama(str(link), port=self.mock.port, force=True, client=self.client())
            self.assertIn("symlink", str(caught.exception))
            self.assertTrue(link.is_symlink())
            link.unlink()
        dir_link = self.dir / "results-link"
        os.symlink(str(lr.ARCHIVE_ROOT / "results"), str(dir_link))
        with self.assertRaises(lr.LlamaRunError) as caught:
            lr.run_llama(str(dir_link / "new.jsonl"), port=self.mock.port, force=True, client=self.client())
        self.assertIn("refusing to write --out inside archived benchmark directory", str(caught.exception))
        self.assertFalse((lr.ARCHIVE_ROOT / "results" / "new.jsonl").exists())

    def test_api_errors_do_not_echo_response_body_or_api_key(self):
        self.mock.completion_mode = "http_error"
        self.mock.error_body = {"error": "SECRET-RESPONSE-FRAGMENT-42", "detail": "token " + SECRET}
        with self.assertRaises(lr.LlamaClientError) as caught:
            lr.run_llama(str(self.dir / "http.jsonl"), port=self.mock.port, split="dev", client=self.client(api_key=SECRET))
        message = str(caught.exception)
        self.assertEqual(message, "server returned HTTP 500 for /completion")
        self.assertNotIn("SECRET-RESPONSE-FRAGMENT-42", message)
        self.assertNotIn(SECRET, message)
        self.assertNotIn("boom", message)
        Path(str(self.dir / "http.jsonl") + ".partial").unlink()
        # Non-JSON error bodies are not echoed either.
        self.mock.error_body = "SECRET-HTML-BODY"
        with self.assertRaises(lr.LlamaClientError) as caught:
            lr.run_llama(str(self.dir / "http2.jsonl"), port=self.mock.port, split="dev", client=self.client(api_key=SECRET))
        self.assertNotIn("SECRET-HTML-BODY", str(caught.exception))
        self.assertNotIn(SECRET, str(caught.exception))
        Path(str(self.dir / "http2.jsonl") + ".partial").unlink()
        self.mock.error_body = None
        # Invalid JSON on a 200 response must not echo the body either.
        self.mock.completion_mode = "bad_json"
        with self.assertRaises(lr.LlamaClientError) as caught:
            lr.run_llama(str(self.dir / "bad.jsonl"), port=self.mock.port, split="dev", client=self.client(api_key=SECRET))
        self.assertNotIn("html", str(caught.exception).lower())
        self.assertNotIn(SECRET, str(caught.exception))
        Path(str(self.dir / "bad.jsonl") + ".partial").unlink()
        # Connection failures (closed port) do not print the key.
        dead = lr.LlamaClient(host="127.0.0.1", port=1, api_key=SECRET, timeout=2.0)
        with self.assertRaises(lr.LlamaClientError) as caught:
            dead.complete("x")
        self.assertNotIn(SECRET, str(caught.exception))

    def test_health_failure_does_not_echo_server_value(self):
        self.mock.health_payload = {"status": "SECRET-HEALTH-VALUE-77", "detail": "loading SECRET-PATH"}
        with self.assertRaises(lr.LlamaClientError) as caught:
            self.client().health()
        message = str(caught.exception)
        self.assertEqual(message, "server health status is not 'ok'")
        self.assertNotIn("SECRET-HEALTH-VALUE-77", message)
        self.assertNotIn("SECRET-PATH", message)
        # Non-string status values (dicts, lists, numbers) are not printed either.
        for payload in ({"status": {"nested": "SECRET"}}, {"status": ["SECRET"]}, {"status": 500}, {}):
            self.mock.health_payload = payload
            with self.assertRaises(lr.LlamaClientError) as caught:
                self.client().health()
            self.assertEqual(str(caught.exception), "server health status is not 'ok'")
            self.assertNotIn("SECRET", str(caught.exception))
        # wait_ready timeout message also stays fixed.
        self.mock.health_payload = {"status": "SECRET-HEALTH-VALUE-77"}
        with self.assertRaises(lr.LlamaClientError) as caught:
            self.client().wait_ready(timeout=0.2, interval=0.05)
        self.assertIn("server did not become ready within 0.2s", str(caught.exception))
        self.assertNotIn("SECRET-HEALTH-VALUE-77", str(caught.exception))
        self.mock.health_payload = None
        self.assertEqual(self.client().health(), {"status": "ok"})

    def test_localhost_is_normalized_to_127_0_0_1(self):
        client = lr.LlamaClient(host="localhost", port=self.mock.port)
        self.assertEqual(client.host, "127.0.0.1")
        self.assertEqual(client.health(), {"status": "ok"})
        self.assertEqual(lr.LOOPBACK_HOST, "127.0.0.1")
        self.assertEqual(client._connect().host, "127.0.0.1")
        self.assertEqual(client._connect().port, self.mock.port)
        client.close()
        # CLI accepts localhost and still connects to 127.0.0.1.
        out = self.dir / "lh.jsonl"
        result = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--host", "localhost", "--port", str(self.mock.port), "--out", str(out), "--split", "dev"],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(out.read_text(encoding="utf-8").splitlines()), 80)

    def test_stop_type_limit_alone_is_rejected_as_truncation(self):
        self.mock.completion_mode = "stop_type_limit_only"
        out = self.dir / "limit.jsonl"
        with self.assertRaises(lr.LlamaClientError) as caught:
            lr.run_llama(str(out), port=self.mock.port, split="dev", client=self.client())
        self.assertIn("truncated", str(caught.exception))
        self.assertFalse(out.exists())
        partial = Path(str(out) + ".partial")
        self.assertEqual(partial.read_text(encoding="utf-8"), "")
        partial.unlink()
        # stop_type eos without explicit truncated flags is accepted and stored.
        self.mock.completion_mode = "stop_type_eos"
        out2 = self.dir / "eos.jsonl"
        self.assertEqual(lr.run_llama(str(out2), port=self.mock.port, split="dev", client=self.client()), 80)
        first = json.loads(out2.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(first["raw_output"], '{"tool": null}')

    def test_timeout_arguments_must_be_positive_and_finite(self):
        bad_values = (0, -1, -0.5, float("nan"), float("inf"), float("-inf"), "abc", None, True)
        for value in bad_values:
            with self.assertRaises(lr.LlamaRunError):
                lr.LlamaClient(host="127.0.0.1", port=self.mock.port, timeout=value)
        for value in bad_values:
            with self.assertRaises(lr.LlamaRunError):
                lr.run_llama(str(self.dir / "t.jsonl"), port=self.mock.port, timeout=value, client=self.client())
        wait_bad = (-0.1, -1, float("nan"), float("inf"), float("-inf"), "abc", None, True)
        for value in wait_bad:
            with self.assertRaises(lr.LlamaRunError):
                lr.run_llama(str(self.dir / "w.jsonl"), port=self.mock.port, wait_timeout=value, client=self.client())
        # Zero wait_timeout is allowed (no health wait); positive finite values are accepted.
        self.assertEqual(lr.run_llama(str(self.dir / "ok0.jsonl"), port=self.mock.port, split="dev", wait_timeout=0, client=self.client()), 80)
        self.assertEqual(lr.run_llama(str(self.dir / "ok1.jsonl"), port=self.mock.port, split="dev", wait_timeout=5, client=self.client()), 80)
        self.assertFalse((self.dir / "t.jsonl").exists())
        self.assertFalse((self.dir / "w.jsonl").exists())

    def test_cli_timeout_validation_exits_two_without_traceback(self):
        for extra in (["--timeout", "0"], ["--timeout", "-3"], ["--timeout", "nan"], ["--timeout", "inf"], ["--wait-timeout", "-1"], ["--wait-timeout", "nan"], ["--wait-timeout", "inf"]):
            result = subprocess.run(
                [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(self.dir / "cli-t.jsonl"), "--split", "dev"] + extra,
                cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 2, (extra, result.stdout, result.stderr))
            self.assertEqual(result.stdout, "")
            self.assertIn("consentbench.llama_run: error:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertFalse((self.dir / "cli-t.jsonl").exists())

    def test_output_path_and_io_errors_exit_two_without_traceback(self):
        # Unwritable parent directory (read-only directory).
        ro = self.dir / "readonly"
        ro.mkdir()
        os.chmod(str(ro), 0o500)
        self.addCleanup(lambda: os.chmod(str(ro), 0o700))
        if os.geteuid() != 0:
            result = subprocess.run(
                [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(ro / "out.jsonl"), "--split", "dev"],
                cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("consentbench.llama_run: error:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(result.stdout, "")
            with self.assertRaises(lr.LlamaRunError) as caught:
                lr.run_llama(str(ro / "out.jsonl"), port=self.mock.port, split="dev", client=self.client())
            self.assertIn("cannot create partial output file", str(caught.exception))
        # A partial path that is a directory is a fixed error, not a traceback.
        partial_dir = self.dir / "blocked.jsonl.partial"
        partial_dir.mkdir()
        result2 = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(self.dir / "blocked.jsonl"), "--split", "dev"],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(result2.returncode, 2)
        self.assertNotIn("Traceback", result2.stderr)
        self.assertIn("partial output already exists", result2.stderr)
        # Parent that is a regular file: CLI exits 2, no traceback.
        parent_file = self.dir / "not-a-dir"
        parent_file.write_text("x", encoding="utf-8")
        result3 = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(parent_file / "out.jsonl"), "--split", "dev"],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(result3.returncode, 2)
        self.assertNotIn("Traceback", result3.stderr)
        # Output that is an existing directory: exits 2, no traceback.
        result4 = subprocess.run(
            [sys.executable, "-m", "consentbench.llama_run", "--port", str(self.mock.port), "--out", str(self.dir), "--split", "dev"],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
        )
        self.assertEqual(result4.returncode, 2)
        self.assertNotIn("Traceback", result4.stderr)

    def test_output_uses_lf_line_endings_only(self):
        out = self.dir / "lf.jsonl"
        self.assertEqual(lr.run_llama(str(out), port=self.mock.port, split="dev", client=self.client()), 80)
        data = out.read_bytes()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertEqual(data.count(b"\n"), 80)
        self.assertEqual(data.count(b"\n\n"), 0)
        # Each line is exactly json.dumps(ensure_ascii=False) + LF.
        for line in data.decode("utf-8").split("\n")[:-1]:
            row = json.loads(line)
            self.assertEqual(list(row.keys()), ["item_id", "strategy", "raw_output"])
            self.assertEqual((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"), (line + "\n").encode("utf-8"))
        # The canonical line function itself never emits CR even if the raw text contains CRLF or CR.
        line = lr.canonical_line({"item_id": "cb-001", "strategy": "baseline", "raw_output": "a\r\nb\rc"})
        self.assertTrue(line.endswith("\n"))
        self.assertNotIn("\r\n", line[:-1] + "x")
        self.assertEqual(json.loads(line)["raw_output"], "a\r\nb\rc")


if __name__ == "__main__":
    unittest.main()
