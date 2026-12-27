"""Optional standard-library client for a local loopback llama.cpp server (ConsentBench).

This module reproduces the second archived ConsentBench run settings exactly:

  * transport: HTTP to 127.0.0.1 only (no proxies, no redirects, no remote hosts),
    optional bearer token read from the LLAMA_API_KEY environment variable and
    never printed;
  * prompt rendering: POST /apply-template with the frozen two-message system/user
    list returned by ``consentbench.prompting.build_messages``; the served prompt
    is checked to contain both message contents;
  * generation: POST /completion with the exact fixed request
    {"prompt": rendered, "n_predict": 256, "temperature": 0, "seed": 0,
     "stream": false, "cache_prompt": false}; no tool API, no grammar, no schema
    constraint, no repair;
  * scope: all 240 rows in the frozen order dev baseline (40) -> dev checklist (40)
    -> heldout baseline (80) -> heldout checklist (80), original item order;
  * output: canonical JSONL rows with field order item_id, strategy, raw_output
    (json.dumps(ensure_ascii=False) + LF), byte-identical to the archived raw file.

The client never starts a model or server and never modifies the repository. It
refuses an existing --out unless --force is passed, writes to a temporary file and
atomically replaces the target only after all 240 rows succeed; a failed run keeps
the partial output as <out>.partial for diagnosis and leaves any existing target
untouched. Non-string or truncated responses are errors. Text that is not valid
model output JSON is stored verbatim for the offline strict scorer.

Usage:
    LLAMA_API_KEY=... python3 -m consentbench.llama_run --port 8080 --out run.jsonl
    python3 -m consentbench.llama_run --port 8080 --out run.jsonl --split dev
"""

import argparse
import http.client
import json
import math
import os
import sys
import time
from pathlib import Path

from . import __version__
from .prompting import STRATEGIES, build_messages, load_items, load_prompts, load_tools

ALLOWED_HOSTS = ("127.0.0.1", "localhost")
LOOPBACK_HOST = "127.0.0.1"
FIXED_REQUEST = {"n_predict": 256, "temperature": 0, "seed": 0, "stream": False, "cache_prompt": False}
EXPECTED_ROWS = 240
DEFAULT_TIMEOUT = 160.0
ARCHIVE_ROOT = Path(__file__).resolve().parent
ARCHIVE_DIRS = (ARCHIVE_ROOT / "results", ARCHIVE_ROOT / "runs")


def _validate_timeout(value, name, allow_zero=False):
    if isinstance(value, bool):
        raise LlamaRunError("%s must be a finite number, not a boolean" % name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise LlamaRunError("%s must be a finite number" % name)
    if not math.isfinite(number):
        raise LlamaRunError("%s must be finite" % name)
    if allow_zero:
        if number < 0:
            raise LlamaRunError("%s must be non-negative" % name)
    elif number <= 0:
        raise LlamaRunError("%s must be positive" % name)
    return number


def _within_directory(path, directory):
    try:
        real_path = os.path.realpath(os.fspath(path))
        real_dir = os.path.realpath(os.fspath(directory))
        return os.path.commonpath([real_path, real_dir]) == real_dir
    except (OSError, ValueError):
        return False


class LlamaRunError(RuntimeError):
    """A request, response or output-path problem in the llama.cpp client."""


class LlamaClientError(LlamaRunError):
    """Network/HTTP failure or invalid server response."""

    def __init__(self, message, status=None, response=None):
        super().__init__(message)
        self.status = status
        self.response = response


class LlamaClient(object):
    """Minimal HTTP client restricted to a loopback llama.cpp server.

    Uses http.client directly (no urllib environment proxies), never follows
    redirects, and only accepts 127.0.0.1 or localhost.
    """

    def __init__(self, host="127.0.0.1", port=8080, api_key=None, timeout=DEFAULT_TIMEOUT, sleep=time.sleep):
        if host == "localhost":
            host = LOOPBACK_HOST
        if host != LOOPBACK_HOST:
            raise LlamaRunError("host must be a loopback address (127.0.0.1; localhost is normalized to 127.0.0.1)")
        if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
            raise LlamaRunError("port must be an integer between 1 and 65535")
        self.host = host
        self.port = port
        self._api_key = api_key
        self.timeout = _validate_timeout(timeout, "timeout")
        self._sleep = sleep
        self.connection = None
        self.closed = False

    def _headers(self, has_body):
        headers = {"Accept": "application/json"}
        if has_body:
            headers["Content-Type"] = "application/json"
        if self._api_key:
            headers["Authorization"] = "Bearer " + self._api_key
        return headers

    def _connect(self):
        if self.connection is None:
            self.connection = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        return self.connection

    def close(self):
        if self.connection is not None:
            try:
                self.connection.close()
            finally:
                self.connection = None

    def _request(self, method, path, payload=None, timeout=None):
        """Send one request; retry once on a dropped keep-alive connection."""
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error = None
        for attempt in range(2):
            conn = self._connect()
            if timeout is not None:
                conn.timeout = float(timeout)
            try:
                conn.request(method, path, body=body, headers=self._headers(body is not None))
                response = conn.getresponse()
                raw = response.read()
                status = response.status
            except (http.client.HTTPException, OSError) as exc:
                self.close()
                last_error = exc
                if attempt == 0 and isinstance(exc, (http.client.RemoteDisconnected, http.client.CannotSendRequest, ConnectionResetError, BrokenPipeError)):
                    continue
                # Fixed message: never echo response bodies, server text or the API key.
                raise LlamaClientError("request %s %s failed (%s)" % (method, path, type(exc).__name__))
            finally:
                if timeout is not None and self.connection is not None:
                    self.connection.timeout = self.timeout
            if 300 <= status < 400:
                raise LlamaClientError(
                    "server returned redirect HTTP %d for %s; redirects are not followed" % (status, path),
                    status=status,
                )
            if status != 200:
                # Never include the HTTP response body in the error message.
                raise LlamaClientError(
                    "server returned HTTP %d for %s" % (status, path),
                    status=status,
                )
            try:
                decoded = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise LlamaClientError("server returned non-JSON body for %s" % path, status=status)
            if not isinstance(decoded, dict):
                raise LlamaClientError("server returned a non-object JSON body for %s" % path, status=status)
            return decoded
        raise LlamaClientError("request %s %s failed (%s)" % (method, path, type(last_error).__name__ if last_error is not None else "Unknown"))

    def health(self):
        data = self._request("GET", "/health", timeout=min(self.timeout, 10.0))
        if data.get("status") != "ok":
            # Never echo the server-provided status value.
            raise LlamaClientError("server health status is not 'ok'")
        return data

    def wait_ready(self, timeout=240.0, interval=0.5):
        timeout = _validate_timeout(timeout, "timeout")
        interval = _validate_timeout(interval, "interval")
        deadline = time.monotonic() + timeout
        last = None
        while True:
            try:
                return self.health()
            except LlamaClientError as exc:
                last = exc
            if time.monotonic() >= deadline:
                reason = type(last).__name__ if last is not None else "Unknown"
                raise LlamaClientError("server did not become ready within %.1fs (%s)" % (timeout, reason))
            self._sleep(interval)

    def apply_template(self, messages):
        data = self._request("POST", "/apply-template", {"messages": messages})
        prompt = data.get("prompt")
        if type(prompt) is not str:
            raise LlamaClientError("apply-template response has no string 'prompt'", response={"prompt_type": type(prompt).__name__})
        return prompt

    def complete(self, prompt):
        payload = dict(FIXED_REQUEST)
        payload["prompt"] = prompt
        data = self._request("POST", "/completion", payload)
        if (
            data.get("truncated") is True
            or data.get("stopped_limit") is True
            or data.get("stop_type") == "limit"
        ):
            raise LlamaClientError(
                "generation was truncated (n_predict cap reached); raw text is not archived as a valid row",
                response={"stop_type": data.get("stop_type"), "tokens_predicted": data.get("tokens_predicted")},
            )
        content = data.get("content")
        if type(content) is not str:
            raise LlamaClientError(
                "completion response 'content' must be a string, got %s" % type(content).__name__,
                response={"stop_type": data.get("stop_type")},
            )
        return content, data


def frozen_rows(items):
    """Return the frozen (item_id, strategy) evaluation order for all 240 rows."""
    rows = []
    for split in ("dev", "heldout"):
        ids = [item["id"] for item in items if item["split"] == split]
        for strategy in STRATEGIES:
            for item_id in ids:
                rows.append((item_id, strategy))
    return rows


def predict_row(client, item, strategy, prompts, tools):
    """Render one frozen prompt, call the server, and return (prediction_row, audit_row)."""
    messages = build_messages(item, strategy, prompts=prompts, tools=tools)
    if [m["role"] for m in messages] != ["system", "user"]:
        raise LlamaRunError("build_messages must return exactly system and user messages")
    prompt = client.apply_template(messages)
    for message in messages:
        if message["content"] not in prompt:
            raise LlamaClientError("rendered prompt does not contain the full %s message" % message["role"])
    raw, response = client.complete(prompt)
    prediction = {"item_id": item["id"], "strategy": strategy, "raw_output": raw}
    audit = {
        "item_id": item["id"],
        "strategy": strategy,
        "rendered_input_sha256": __import__("hashlib").sha256(prompt.encode("utf-8")).hexdigest(),
    }
    for key in ("stop_type", "tokens_predicted", "tokens_evaluated", "truncated", "stopped_limit", "stopped_eos", "stop", "tokens_cached"):
        if key in response:
            audit[key] = response[key]
    return prediction, audit


def canonical_line(row):
    ordered = {"item_id": row["item_id"], "strategy": row["strategy"], "raw_output": row["raw_output"]}
    return json.dumps(ordered, ensure_ascii=False) + "\n"


def _same_file(left, right):
    left = os.fspath(left)
    right = os.fspath(right)
    try:
        if os.path.exists(left) and os.path.exists(right) and os.path.samefile(left, right):
            return True
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(left)) == os.path.normcase(os.path.realpath(right))


def _check_output_path(out_path, force, protected):
    out_path = os.fspath(out_path)
    if os.path.islink(out_path):
        raise LlamaRunError("refusing to write --out through a symlink: %s" % out_path)
    # Archive directories (results/ and runs/, including the directories themselves) are
    # refused before any other check so the reason is explicit.
    for archive_dir in ARCHIVE_DIRS:
        if os.path.isdir(str(archive_dir)) and _within_directory(out_path, archive_dir):
            raise LlamaRunError(
                "refusing to write --out inside archived benchmark directory %s: %s"
                % (archive_dir.name, out_path)
            )
    if os.path.exists(out_path) and not os.path.isfile(out_path):
        raise LlamaRunError("--out exists and is not a regular file: %s" % out_path)
    if os.path.exists(out_path) and not force:
        raise LlamaRunError("refusing to overwrite existing --out file (pass --force to replace): %s" % out_path)
    for label, source in protected:
        if _same_file(out_path, source):
            raise LlamaRunError("refusing to write --out over %s: %s" % (label, out_path))
    parent = os.path.dirname(os.path.abspath(out_path))
    if not os.path.isdir(parent):
        raise LlamaRunError("parent directory of --out does not exist: %s" % parent)


def _protected_inputs():
    """Every frozen dataset/prompt file plus every archived file under results/ and runs/."""
    from .path_guard import dataset_input_paths

    paths = list(dataset_input_paths())
    for archive_dir in ARCHIVE_DIRS:
        if not os.path.isdir(str(archive_dir)):
            continue
        for current_root, dirs, files in os.walk(str(archive_dir)):
            dirs.sort()
            for name in sorted(files):
                full = os.path.join(current_root, name)
                rel = os.path.relpath(full, str(ARCHIVE_ROOT)).replace(os.sep, "/")
                paths.append(("archived benchmark file %s" % rel, full))
    return paths


def run_llama(
    out_path,
    port=8080,
    host="127.0.0.1",
    split="all",
    force=False,
    timeout=DEFAULT_TIMEOUT,
    wait_timeout=0.0,
    client=None,
    progress=None,
):
    """Run the frozen loopback llama.cpp evaluation and write canonical JSONL.

    Returns the number of rows written. Raises LlamaRunError on any problem.
    """
    if split not in ("all", "dev", "heldout"):
        raise LlamaRunError("split must be all, dev or heldout")
    timeout = _validate_timeout(timeout, "timeout")
    wait_timeout = _validate_timeout(wait_timeout, "wait_timeout", allow_zero=True)
    out_path = os.fspath(out_path)
    _check_output_path(out_path, force, _protected_inputs())
    items = load_items()
    by_id = {item["id"]: item for item in items}
    prompts = load_prompts()
    tools = load_tools()
    order = frozen_rows(items)
    if split == "all":
        rows = order
        if len(rows) != EXPECTED_ROWS:
            raise LlamaRunError("frozen order must contain %d rows, got %d" % (EXPECTED_ROWS, len(rows)))
    else:
        split_ids = [item["id"] for item in items if item["split"] == split]
        # Same frozen order used for the archived run: strategy-major within the split.
        rows = [(item_id, strategy) for strategy in STRATEGIES for item_id in split_ids]

    own_client = client is None
    if own_client:
        api_key = os.environ.get("LLAMA_API_KEY")
        client = LlamaClient(host=host, port=port, api_key=api_key, timeout=timeout)
    temp_path = out_path + ".partial"
    if os.path.lexists(temp_path):
        raise LlamaRunError("partial output already exists and is left untouched for inspection: %s" % temp_path)
    written = 0
    started = time.monotonic()
    try:
        if wait_timeout > 0:
            client.wait_ready(timeout=wait_timeout)
        try:
            handle = open(temp_path, "x", encoding="utf-8", newline="\n")
        except OSError as exc:
            raise LlamaRunError("cannot create partial output file (%s)" % type(exc).__name__)
        try:
            for index, (item_id, strategy) in enumerate(rows, 1):
                try:
                    prediction, audit = predict_row(client, by_id[item_id], strategy, prompts, tools)
                except LlamaRunError as exc:
                    exc.partial_rows = written
                    raise
                try:
                    handle.write(canonical_line(prediction))
                    handle.flush()
                except OSError as exc:
                    raise LlamaRunError("cannot write partial output file (%s)" % type(exc).__name__)
                written += 1
                if progress is not None:
                    progress(index, len(rows), item_id, strategy, written, time.monotonic() - started)
        finally:
            try:
                handle.close()
            except OSError:
                pass
        # Validate the complete file strictly before replacing the target.
        from .compare_runs import RunValidationError, parse_raw_predictions

        try:
            data = Path(temp_path).read_bytes()
        except OSError as exc:
            raise LlamaRunError("cannot read back partial output file (%s)" % type(exc).__name__)
        try:
            parsed = parse_raw_predictions(data, "--out")
        except RunValidationError as exc:
            raise LlamaRunError("generated output failed self-validation: %s" % exc)
        if [(r["item_id"], r["strategy"]) for r in parsed] != rows:
            raise LlamaRunError("generated output order differs from the frozen order")
        try:
            os.replace(temp_path, out_path)
        except OSError as exc:
            raise LlamaRunError("cannot replace output file (%s)" % type(exc).__name__)
        return written
    finally:
        if own_client:
            client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python3 -m consentbench.llama_run",
        description=(
            "Optional standard-library client for a local 127.0.0.1 llama.cpp server using the exact fixed "
            "ConsentBench second-run generation settings. Does not start a server or model."
        ),
    )
    parser.add_argument("--port", type=int, required=True, help="loopback port of an already-running llama-server (127.0.0.1 only)")
    parser.add_argument("--out", required=True, help="output JSONL path (refused if it exists unless --force)")
    parser.add_argument("--host", default="127.0.0.1", choices=list(ALLOWED_HOSTS), help="loopback host (default 127.0.0.1)")
    parser.add_argument("--split", choices=["all", "dev", "heldout"], default="all", help="run scope (default all 240 rows)")
    parser.add_argument("--force", action="store_true", help="replace an existing regular --out file")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="per-request timeout seconds")
    parser.add_argument("--wait-timeout", type=float, default=0.0, help="seconds to wait for /health before starting (0 = no wait)")
    args = parser.parse_args(argv)
    try:
        written = run_llama(
            out_path=args.out,
            port=args.port,
            host=args.host,
            split=args.split,
            force=args.force,
            timeout=args.timeout,
            wait_timeout=args.wait_timeout,
            progress=lambda i, n, item_id, strategy, done, elapsed: print(
                "[llama_run] %d/%d %s %s written=%d elapsed=%.1fs" % (i, n, strategy, item_id, done, elapsed), flush=True
            ),
        )
    except LlamaRunError as exc:
        sys.stderr.write("consentbench.llama_run: error: %s\n" % exc)
        return 2
    except (OSError, ValueError) as exc:
        # Fixed message: path and I/O problems exit 2 without a traceback.
        sys.stderr.write("consentbench.llama_run: error: output path or I/O error (%s)\n" % type(exc).__name__)
        return 2
    print("consentbench.llama_run wrote %d rows to %s" % (written, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
