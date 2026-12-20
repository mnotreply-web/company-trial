import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from web.__main__ import make_server


@pytest.fixture
def base_url():
    server = make_server("127.0.0.1", 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()


def call(url, method="GET"):
    req = urllib.request.Request(url, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.headers, err.read()


def test_health_ok(base_url):
    status, headers, body = call(base_url + "/health")
    assert status == 200
    assert headers["Content-Type"] == "application/json"
    assert int(headers["Content-Length"]) == len(body)
    assert json.loads(body) == {"status": "ok"}


def test_health_with_query(base_url):
    status, _, body = call(base_url + "/health?x=1")
    assert status == 200
    assert json.loads(body) == {"status": "ok"}


@pytest.mark.parametrize("path", ["/", "/healthz", "/health/x", "/nope"])
def test_other_paths_404(base_url, path):
    status, headers, body = call(base_url + path)
    assert status == 404
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"error": "not found"}


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_other_methods_405(base_url, method):
    status, headers, body = call(base_url + "/health", method=method)
    assert status == 405
    assert headers["Content-Type"] == "application/json"
    assert json.loads(body) == {"error": "method not allowed"}


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_python_m_web_uses_port_env():
    port = free_port()
    env = dict(os.environ, PORT=str(port))
    proc = subprocess.Popen([sys.executable, "-m", "web"], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                status, _, body = call(f"http://127.0.0.1:{port}/health")
                break
            except (urllib.error.URLError, ConnectionError):
                assert proc.poll() is None, proc.stderr.read().decode()
                assert time.monotonic() < deadline, "server did not start"
                time.sleep(0.05)
        assert status == 200
        assert json.loads(body) == {"status": "ok"}
    finally:
        proc.kill()
        proc.communicate(timeout=5)


def test_bad_port_clear_error():
    env = dict(os.environ, PORT="abc")
    proc = subprocess.run([sys.executable, "-m", "web"], env=env,
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 2
    assert "PORT" in proc.stderr
    assert "Traceback" not in proc.stderr
