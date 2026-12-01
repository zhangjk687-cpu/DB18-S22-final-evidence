# -*- coding: utf-8 -*-
"""
[项目名称已脱敏] V1.3.2 · 第二阶段工作台 · 后端入口
================================================================
依据：任务书第一部分 1.1 / 1.3 + 第八部分阶段 A。
只用 Python 标准库（http.server）。不连真实系统、不发邮件、不产生费用。

- 监听 127.0.0.1:8767（与 KaigeMail 8765 隔离），本机访问，不开放公网。
- 启动时检查端口占用：8767 被占就报错退出，不抢端口。
- 全部路径按本文件自身位置定位（backend/ 上一级即 07-工作台/），不写死绝对路径。
- 静态文件只放行 frontend/ 下的 index.html、css/、js/，防目录穿越。
- 日志写 07-工作台/logs/workbench.log，不含密码与会话令牌。

启动：python3 backend/app.py [--port 8767]
"""
import argparse
import json
import os
import socket
import sys
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
WORKBENCH_ROOT = os.path.dirname(BACKEND_DIR)
FRONTEND_DIR = os.path.join(WORKBENCH_ROOT, "frontend")
LOGS_DIR = os.path.join(WORKBENCH_ROOT, "logs")

sys.path.insert(0, BACKEND_DIR)

from routes.api import ApiHandler, ApiError  # noqa: E402

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8767
SESSION_COOKIE = "session"


def write_log(level, message):
    """写工作台日志（不含密码与会话令牌；调用方只传脱敏内容）。"""
    os.makedirs(LOGS_DIR, exist_ok=True)
    path = os.path.join(LOGS_DIR, "workbench.log")
    import datetime
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(path, "a", encoding="utf-8") as f:
        f.write("[%s] [%s] %s\n" % (stamp, level, message))


class WorkbenchHandler(BaseHTTPRequestHandler):
    api = None  # 由 main() 注入 ApiHandler 实例
    protocol_version = "HTTP/1.1"

    # -- 工具 ---------------------------------------------------------------
    def log_message(self, fmt, *args):  # 静默默认请求日志，改走 workbench.log
        return

    def _send_json(self, status, payload, set_cookie=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if set_cookie is not None:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type):
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _session_token(self):
        cookie = SimpleCookie(self.headers.get("Cookie") or "")
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel is not None else None

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError(400, "请求体不是合法 JSON")

    # -- 路由 ---------------------------------------------------------------
    def _split_path(self):
        """拆路径与查询串：返回 (路径段列表, 查询字典，单值)。"""
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        return parts, query

    def do_GET(self):
        try:
            parts, query = self._split_path()
            if parts in ([], ["index.html"]):
                self._send_file(os.path.join(FRONTEND_DIR, "index.html"),
                                "text/html; charset=utf-8")
            elif parts and parts[0] == "css":
                self._send_static("/".join(parts), "text/css; charset=utf-8")
            elif parts and parts[0] == "js":
                self._send_static("/".join(parts),
                                  "application/javascript; charset=utf-8")
            elif parts == ["api", "me"]:
                self._send_json(200, self.api.me(self._session_token()))
            elif parts == ["api", "overview"]:
                self._send_json(200, self.api.overview(self._session_token()))
            elif parts == ["api", "discovery", "runs"]:
                self._send_json(
                    200, self.api.list_discovery_runs(
                        self._session_token(), query))
            elif parts == ["api", "discovery", "place-ids"]:
                self._send_json(
                    200, self.api.list_place_ids(
                        self._session_token(), query))
            elif parts == ["api", "discovery", "candidates"]:
                self._send_json(
                    200, self.api.list_candidates(
                        self._session_token(), query))
            elif (len(parts) == 4 and parts[:3] == ["api", "discovery",
                                                    "candidates"]):
                self._send_json(
                    200, self.api.get_candidate(
                        self._session_token(), parts[3]))
            elif parts == ["api", "companies"]:
                self._send_json(
                    200, self.api.list_companies(
                        self._session_token(), query))
            elif parts == ["api", "companies", "merge-requests"]:
                self._send_json(
                    200, self.api.list_merge_requests(
                        self._session_token(), query))
            elif (len(parts) == 3 and parts[:2] == ["api", "companies"]):
                self._send_json(
                    200, self.api.get_company(
                        self._session_token(), parts[2]))
            elif parts == ["api", "lockout-status"]:
                self._send_json(
                    200, self.api.lockout_status(
                        self._session_token(), query.get("username", "")))
            elif parts and parts[0] == "api":
                # 阶段 C/D/E 新增接口（04/05/06 页）：分发到 routes/pages456。
                from routes import pages456 as p456
                status, payload = p456.dispatch_get(
                    self.api, "/" + "/".join(parts), self._session_token(),
                    {k: [v] for k, v in query.items()})
                self._send_json(status, payload)
            else:
                self._send_json(404, {"error": "不存在的地址"})
        except ApiError as e:
            payload = {"error": e.message}
            payload.update(getattr(e, "payload", {}) or {})
            self._send_json(e.status, payload)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001 - 兜底 500，不泄露堆栈
            write_log("error", "GET %s 异常：%s" % (self.path, type(e).__name__))
            try:
                self._send_json(500, {"error": "服务器内部错误"})
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_static(self, rel_path, content_type):
        # 防目录穿越：只允许 frontend/ 下的真实文件。
        target = os.path.abspath(os.path.join(FRONTEND_DIR, rel_path))
        if not target.startswith(os.path.abspath(FRONTEND_DIR) + os.sep):
            self._send_json(403, {"error": "禁止访问"})
            return
        if not os.path.isfile(target):
            self._send_json(404, {"error": "不存在的文件"})
            return
        self._send_file(target, content_type)

    def do_POST(self):
        try:
            body = self._read_json_body()
            parts, _query = self._split_path()
            if parts == ["api", "login"]:
                result = self.api.login(body,
                                        source=self.client_address[0])
                cookie = ("%s=%s; HttpOnly; SameSite=Lax; Path=/"
                          % (SESSION_COOKIE, result["token"]))
                self._send_json(200, {
                    "username": result["username"],
                    "role": result["role"],
                    "must_change_password":
                        result["must_change_password"],
                }, set_cookie=cookie)
            elif parts == ["api", "unlock-account"]:
                result = self.api.unlock_account(self._session_token(), body)
                self._send_json(200, result)
            elif parts == ["api", "logout"]:
                result = self.api.logout(self._session_token())
                cookie = ("%s=; HttpOnly; SameSite=Lax; Path=/;"
                          " Max-Age=0" % SESSION_COOKIE)
                self._send_json(200, result, set_cookie=cookie)
            elif parts == ["api", "change-password"]:
                result = self.api.change_password(self._session_token(), body)
                self._send_json(200, result)
            elif parts == ["api", "discovery", "runs"]:
                self._send_json(200, self.api.create_discovery_run(
                    self._session_token(), body))
            elif parts == ["api", "discovery", "candidates"]:
                self._send_json(200, self.api.submit_candidate(
                    self._session_token(), body))
            elif parts == ["api", "discovery", "candidates", "import"]:
                self._send_json(200, self.api.import_candidates(
                    self._session_token(), body))
            elif (len(parts) == 5 and parts[:3] == ["api", "discovery",
                                                    "candidates"]
                    and parts[4] == "review"):
                self._send_json(200, self.api.review_candidate(
                    self._session_token(), parts[3], body))
            elif (len(parts) == 5 and parts[:3] == ["api", "discovery",
                                                    "candidates"]
                    and parts[4] == "verify-website"):
                self._send_json(200, self.api.verify_website(
                    self._session_token(), parts[3], body))
            elif parts == ["api", "companies"]:
                self._send_json(200, self.api.create_company(
                    self._session_token(), body))
            elif (len(parts) == 4 and parts[:2] == ["api", "companies"]
                    and parts[3] == "update"):
                self._send_json(200, self.api.update_company(
                    self._session_token(), parts[2], body))
            elif (len(parts) == 4 and parts[:2] == ["api", "companies"]
                    and parts[3] == "score"):
                self._send_json(200, self.api.rescore_company(
                    self._session_token(), parts[2], body))
            elif (len(parts) == 4 and parts[:2] == ["api", "companies"]
                    and parts[3] == "soft-delete"):
                self._send_json(200, self.api.soft_delete_company(
                    self._session_token(), parts[2], body))
            elif (len(parts) == 4 and parts[:2] == ["api", "companies"]
                    and parts[3] == "merge-request"):
                self._send_json(200, self.api.create_merge_request(
                    self._session_token(), parts[2], body))
            elif (len(parts) == 5 and parts[:3] == ["api", "companies",
                                                    "merge-requests"]
                    and parts[4] == "review"):
                self._send_json(200, self.api.review_merge_request(
                    self._session_token(), parts[3], body))
            elif parts and parts[0] == "api":
                # 阶段 C/D/E 新增接口（04/05/06 页）：分发到 routes/pages456。
                from routes import pages456 as p456
                status, payload = p456.dispatch_post(
                    self.api, "/" + "/".join(parts), self._session_token(),
                    body)
                self._send_json(status, payload)
            else:
                self._send_json(404, {"error": "不存在的地址"})
        except ApiError as e:
            payload = {"error": e.message}
            payload.update(getattr(e, "payload", {}) or {})
            self._send_json(e.status, payload)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001 - 兜底 500，不泄露堆栈
            write_log("error", "POST %s 异常：%s"
                      % (self.path, type(e).__name__))
            try:
                self._send_json(500, {"error": "服务器内部错误"})
            except (BrokenPipeError, ConnectionResetError):
                pass


class WorkbenchHTTPServer(ThreadingHTTPServer):
    """工作台 HTTP 服务：Windows 下监听 socket 用 SO_EXCLUSIVEADDRUSE 独占端口，
    防止其他进程抢占本服务端口；Linux 下保持 SO_REUSEADDR（便于重启复用端口）。
    Windows 的 SO_REUSEADDR 允许重复绑定同一端口，不能用来防抢占。"""
    if sys.platform == "win32":
        allow_reuse_address = False

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(
                socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main():
    parser = argparse.ArgumentParser(description="V1.3.2 第二阶段工作台")
    parser.add_argument("--port", type=int, default=None,
                        help="监听端口（默认 8767，可用环境变量 WORKBENCH_PORT 覆盖）")
    parser.add_argument("--host", default=DEFAULT_HOST,
                        help="监听地址（默认 127.0.0.1，不开放公网）")
    args = parser.parse_args()
    port = args.port
    if port is None:
        port = int(os.environ.get("WORKBENCH_PORT", DEFAULT_PORT))
    host = args.host

    WorkbenchHandler.api = ApiHandler(write_log)
    server = None
    try:
        server = WorkbenchHTTPServer((host, port), WorkbenchHandler)
    except OSError as e:
        # 端口被占：报错退出，不抢端口（任务书 1.3：先检查占用，不能影响 8765）。
        print("启动失败：端口 %s:%d 被占用或无法绑定（%s），请检查占用后重试，"
              "不要抢占该端口。" % (host, port, e))
        write_log("error", "启动失败：端口 %d 被占或无法绑定" % port)
        sys.exit(1)
    write_log("info", "工作台启动：http://%s:%d（本机访问）" % (host, port))
    print("[项目名称已脱敏] V1.3.2 工作台已启动：http://%s:%d"
          % (host, port))
    print("本机访问，不开放公网；按 Ctrl+C 停止。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n工作台已停止。")
        write_log("info", "工作台停止")
        sys.exit(0)


if __name__ == "__main__":
    main()
