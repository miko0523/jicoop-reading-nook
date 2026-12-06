"""测试助手：把 app/ 复制进临时沙盒、写一份合成 config.json，起真实的 app.py 子进程。

不碰真配置、不碰真数据；数据目录可以跨多次启动复用（用来测「换配置重启」）。
"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app")


def copy_app(dest, with_web=False):
    for name in os.listdir(APP_DIR):
        if name.endswith(".py"):
            shutil.copy(os.path.join(APP_DIR, name), os.path.join(dest, name))
    if with_web:
        shutil.copytree(os.path.join(APP_DIR, "web"), os.path.join(dest, "web"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def import_only(config, extra_env=None):
    """只 import app（不监听），用来测启动闸门：返回 CompletedProcess。"""
    tmp = tempfile.mkdtemp(prefix="rn-live-import-")
    try:
        copy_app(tmp)
        config = {"data_dir": os.path.join(tmp, "data"), **config}
        with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False)
        env = {**os.environ, **(extra_env or {})}
        return subprocess.run([sys.executable, "-c", "import app"], cwd=tmp, env=env,
                              capture_output=True, text=True, timeout=15)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class LiveApp:
    """一个沙盒代码目录 + 一个数据目录；start(config) 起服务，stop() 停，restart 可换配置。"""

    def __init__(self, data_dir=None):
        self.code = tempfile.mkdtemp(prefix="rn-live-code-")
        copy_app(self.code, with_web=True)
        self.own_data = data_dir is None
        self.data = data_dir or tempfile.mkdtemp(prefix="rn-live-data-")
        self.proc = None
        self.port = None
        self.cookie = None

    def start(self, config, extra_env=None):
        self.stop()
        self.port = free_port()
        config = {"host": "127.0.0.1", **config, "port": self.port, "data_dir": self.data}
        with open(os.path.join(self.code, "config.json"), "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False)
        env = {**os.environ, **(extra_env or {})}
        self.proc = subprocess.Popen([sys.executable, os.path.join(self.code, "app.py")],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                break
            except OSError:
                if self.proc.poll() is not None:
                    raise RuntimeError(self.proc.stderr.read().decode()) from None
                time.sleep(0.05)
        self.cookie = None
        return self

    def login(self, passcode):
        status, headers, body = self.req("POST", "/api/login", {"passcode": passcode})
        assert status == 200, (status, body)
        self.cookie = headers["set-cookie"].split(";")[0]
        return self.cookie

    def req(self, method, path, body=None, headers=None, token=None, cookie=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        if cookie and self.cookie:
            hdrs["Cookie"] = self.cookie
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        got = {k.lower(): v for k, v in resp.getheaders()}
        conn.close()
        return resp.status, got, data

    def json(self, method, path, body=None, **kw):
        status, _, data = self.req(method, path, body, **kw)
        try:
            return status, json.loads(data)
        except json.JSONDecodeError:
            return status, data.decode("utf-8", "replace")

    def stop(self):
        if not self.proc:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)
        self.proc.stdout.close()
        self.proc.stderr.close()
        self.proc = None

    def close(self):
        self.stop()
        shutil.rmtree(self.code, ignore_errors=True)
        if self.own_data:
            shutil.rmtree(self.data, ignore_errors=True)
