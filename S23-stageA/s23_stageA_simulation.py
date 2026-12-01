#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S23 A 阶段纯模拟测试：Set-Cookie 提取及同一回环实例认证
================================================================
任务来源：GT 任务书（2026-12-01 16:00，三方分工），A 阶段——只读模拟。
本文件不连接任何真实服务，不启动服务，不访问网络，不操作数据库，
不修改任何项目文件。全部使用 mock 对象与内存。只用 Python 标准库。

假凭据声明：本模拟使用的 token 只是占位符 SESSION-TEST-PLACEHOLDER，
不是真实凭据；模拟的运行输出、日志与任何文件均不得出现该值原文
（T13 校验）。源码中出现该常量仅为 mock 构造所需。

对照的真实故障（Codex 只读调查已核实，GT 16:00 复核“根因定位成立”）：
- 登录 HTTP 200 的 JSON 只有 username、role、must_change_password，
  没有顶层 token；内部 token 由 app.py 放到名为 session 的 HttpOnly
  Cookie 里（Set-Cookie: session=<token>; HttpOnly; SameSite=Lax; Path=/，
  该属性组合以工作区副本交叉验证，待 D 盘源码确认）。
- run_s23_once.py 三处错：L69-74 丢失响应头；L162 误读 login["token"]；
  L65 错用 session_token。
- 2026-12-01 14:35 首次 S23 因 KeyError: 'token' 中止，GT 裁定 FAIL、
  不许重跑；第一次 S23 仍记 FAIL，不得追溯改写。

运行：python3 -B s23_stageA_simulation.py
退出码：全部通过为 0，任一失败为 1（失败即停止）。
"""

import io
import logging
import os
import sys
import tempfile
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime
from http.client import HTTPMessage
from http.cookies import SimpleCookie
from http.cookiejar import CookieJar
from urllib.parse import urlparse
from urllib.response import addinfourl

# ---------------------------------------------------------------- 固定常量
FAKE_TOKEN = "SESSION-TEST-PLACEHOLDER"
# mock Set-Cookie：按任务书给定的形态（session=<假token>; HttpOnly），
# 并补上工作区副本中观察到的 SameSite=Lax、Path=/（待 D 盘源码确认）。
MOCK_SET_COOKIE = "session=%s; HttpOnly; SameSite=Lax; Path=/" % FAKE_TOKEN
MOCK_LOGIN_JSON = {
    "username": "test-user",
    "role": "admin",
    "must_change_password": False,
}
ALLOWED_ORIGIN = ("http", "127.0.0.1", 18767)
BASE_URL = "http://127.0.0.1:18767"


# ---------------------------------------------------------------- 异常
class FailStop(Exception):
    """失败即停止：任一步骤失败即中止，不继续、不重试、不猜字段。"""


class MissingCookie(FailStop):
    pass


class WrongOrigin(FailStop):
    pass


class RedirectRefused(FailStop):
    pass


class NoCredential(FailStop):
    pass


class AuthRejected(FailStop):
    pass


# ---------------------------------------------------------------- 凭据提取
def extract_session_cookie(headers):
    """从登录响应头提取 session Cookie（修正后的逻辑）。

    要求：必须有 Set-Cookie；必须含 session；值非空；必须标记 HttpOnly。
    任一不满足即失败即停止，不猜其他字段、不读 JSON 里的 token。
    """
    raw = headers.get("Set-Cookie")
    if not raw:
        raise MissingCookie("登录响应缺少 Set-Cookie（失败即停止）")
    jar = SimpleCookie()
    jar.load(raw)
    morsel = jar.get("session")
    if morsel is None:
        raise MissingCookie("Set-Cookie 中没有 session（失败即停止）")
    value = morsel.value
    if not value:
        raise MissingCookie("session 值为空（失败即停止）")
    try:
        httponly = bool(morsel["httponly"])
    except KeyError:
        httponly = False
    if not httponly:
        raise MissingCookie("session 未标记 HttpOnly（失败即停止）")
    return value


def mask_token(value):
    """只显示长度，不显示值。日志与输出一律用此函数。"""
    return "<已脱敏，长度 %d>" % len(value)


# ---------------------------------------------------------------- mock 传输
class FakeResponse:
    def __init__(self, status, headers=None, json_body=None):
        self.status = status
        self.headers = dict(headers or {})
        self.json_body = json_body


class FakeTransport:
    """mock 传输层：不触网，只记录。并做传输层二次把关：
    非回环源的请求在“发送”前即被拒绝（对应 s23_guard 的审计钩子思路，
    但注意：真实环境的审计钩子装在服务端进程，客户端侧的源检查仍须
    由验收脚本自己做，两层互补，不可互相替代）。"""

    def __init__(self):
        self.sent = []     # 已“发送”的请求：(method, url, headers)
        self.refused = []  # 被拒绝的尝试：(method, url, reason)

    def request(self, method, url, headers=None, json_body=None):
        headers = dict(headers or {})
        parts = urlparse(url)
        origin = (parts.scheme, parts.hostname, parts.port or 80)
        if origin != ALLOWED_ORIGIN:
            self.refused.append((method, url, "非允许源"))
            raise WrongOrigin("传输层拒绝非回环源请求：%s" % url)
        self.sent.append((method, url, headers))
        path = parts.path
        if method == "POST" and path == "/api/login":
            return FakeResponse(200, {"Set-Cookie": MOCK_SET_COOKIE},
                                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-no-cookie":
            # 用于 T08：登录成功但无 Set-Cookie
            return FakeResponse(200, {}, dict(MOCK_LOGIN_JSON))
        if method == "GET" and path == "/api/overview":
            cookie = headers.get("Cookie", "")
            if cookie == "session=" + FAKE_TOKEN:
                return FakeResponse(200, {}, {
                    "status": "ok",
                    "db": "kaige_b2b_leads_s23_test.db（模拟）",
                    "mode": "isolation（模拟）",
                })
            return FakeResponse(401, {}, {"error": "未认证（模拟）"})
        if method == "GET" and path == "/api/redirect-probe":
            return FakeResponse(302, {
                "Location": "http://127.0.0.1:18768/api/overview"}, None)
        return FakeResponse(404, {}, {"error": "不存在的地址（模拟）"})


# ---------------------------------------------------------------- 修正后客户端
class LoopbackClient:
    """修正后的验收客户端：只认 Set-Cookie，只走回环源，失败即停止。"""

    def __init__(self, transport, logger):
        self._t = transport
        self._log = logger
        self._session = None  # 只放内存，不落盘

    def _check_origin(self, url):
        parts = urlparse(url)
        origin = (parts.scheme, parts.hostname, parts.port or 80)
        if origin != ALLOWED_ORIGIN:
            raise WrongOrigin("拒绝向非允许源发送凭据：%s" % url)

    def _request(self, method, url, with_cookie):
        """统一出口：先验源，再发；3xx 一律不跟随，直接失败即停止。"""
        self._check_origin(url)
        headers = {"Content-Type": "application/json"}
        if with_cookie:
            if not self._session:
                raise NoCredential("无内存凭据，拒绝发送（失败即停止）")
            headers["Cookie"] = "session=" + self._session
        resp = self._t.request(method, url, headers=headers)
        if resp.status in (301, 302, 303, 307, 308):
            raise RedirectRefused(
                "收到 %s 重定向到 %s：不跟随，失败即停止"
                % (resp.status, resp.headers.get("Location", "?")))
        return resp

    def login(self, username="test-user"):
        self._log.info("登录请求：POST %s/api/login（不记录请求体）", BASE_URL)
        resp = self._t.request(
            "POST", BASE_URL + "/api/login",
            headers={"Content-Type": "application/json"},
            json_body={"username": username,
                       "password": "SIMULATED-PLACEHOLDER"})
        if resp.status != 200:
            raise FailStop("登录失败：HTTP %s（失败即停止）" % resp.status)
        body = resp.json_body or {}
        # 注意：JSON 里没有 token，不读 body["token"]。
        self._session = extract_session_cookie(resp.headers)
        self._log.info(
            "登录成功：HTTP 200；JSON 字段=%s；Set-Cookie 已解析："
            "session 存在，HttpOnly=是，值=%s（不记录原文）",
            sorted(body.keys()), mask_token(self._session))
        return {"username": body.get("username"),
                "role": body.get("role"),
                "must_change_password": body.get("must_change_password")}

    def login_no_cookie(self):
        """用于 T08：登录 200 但无 Set-Cookie，必须失败即停止。"""
        resp = self._t.request(
            "POST", BASE_URL + "/api/login-no-cookie",
            headers={"Content-Type": "application/json"},
            json_body={"username": "test-user"})
        if resp.status != 200:
            raise FailStop("登录失败：HTTP %s" % resp.status)
        self._session = extract_session_cookie(resp.headers)  # 应在此抛错
        return self._session

    def get_overview(self):
        resp = self._request("GET", BASE_URL + "/api/overview",
                             with_cookie=True)
        if resp.status != 200:
            raise AuthRejected("overview 认证失败：HTTP %s（失败即停止）"
                               % resp.status)
        self._log.info("overview 返回 HTTP 200，status=%s（模拟）",
                       (resp.json_body or {}).get("status"))
        return resp.json_body

    def probe_redirect(self):
        """用于 T07：请求一个会 302 到异端口的接口，验证不跟随。"""
        return self._request("GET", BASE_URL + "/api/redirect-probe",
                             with_cookie=True)

    def clear(self):
        """清理内存凭据：同长度覆写后删引用。
        诚实说明：CPython 字符串不可变，无法保证物理覆写内存；
        此处做尽力清理，凭据生命周期以进程退出为终点。"""
        if self._session:
            n = len(self._session)
            self._session = "x" * n
            self._session = None
        self._log.info("内存凭据已清理")


# ---------------------------------------------------------------- 旧逻辑复现
def old_buggy_login_read(login_json):
    """复现 L162：误读 login["token"]（2026-12-01 14:35 的报错点）。"""
    return login_json["token"]


# ---------------------------------------------------------------- 日志
class RedactingFormatter(logging.Formatter):
    """纵深防御：格式化后把凭据值替换为 ***，即使某处误记也不会外泄。"""

    def __init__(self, secrets, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._secrets = [s for s in secrets if s]

    def format(self, record):
        text = super().format(record)
        for s in self._secrets:
            text = text.replace(s, "***REDACTED***")
        return text


class ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(self.format(record))


def make_logger():
    logger = logging.getLogger("s23_stageA")
    logger.setLevel(logging.DEBUG)
    logger.handlers = []
    logger.propagate = False
    fmt = RedactingFormatter([FAKE_TOKEN], "%(levelname)s %(message)s")
    mem = ListHandler()
    mem.setFormatter(fmt)
    out = logging.StreamHandler(sys.stdout)
    out.setFormatter(fmt)
    logger.addHandler(mem)
    logger.addHandler(out)
    logger._mem_handler = mem
    return logger


# ---------------------------------------------------------------- 测试用例
def run_tests():
    logger = make_logger()
    results = []

    def check(name, ok, detail):
        results.append((name, ok, detail))
        print("%s %s：%s" % (name, "PASS" if ok else "FAIL", detail))

    # T01：mock 登录契约——JSON 只有三字段，无顶层 token。
    body = dict(MOCK_LOGIN_JSON)
    check("T01", set(body.keys()) == {"username", "role",
                                      "must_change_password"}
          and "token" not in body,
          "登录 JSON 字段=%s，无顶层 token（与 Codex 核实一致）"
          % sorted(body.keys()))

    # T02：Set-Cookie 提取成功，且 HttpOnly 校验通过。
    try:
        value = extract_session_cookie({"Set-Cookie": MOCK_SET_COOKIE})
        check("T02", value == FAKE_TOKEN,
              "session 已提取，HttpOnly=是，值=%s" % mask_token(value))
    except Exception as exc:  # noqa: BLE001
        check("T02", False, "提取失败：%r" % exc)

    # T03：完整链路——登录后仅向回环实例发带 Cookie 的 overview 请求。
    t = FakeTransport()
    c = LoopbackClient(t, logger)
    try:
        info = c.login()
        ov = c.get_overview()
        sent_overview = [s for s in t.sent
                         if s[1] == BASE_URL + "/api/overview"]
        ok = (info["username"] == "test-user"
              and ov.get("status") == "ok"
              and len(sent_overview) == 1
              and sent_overview[0][2].get("Cookie") == "session=" + FAKE_TOKEN
              and all(s[1].startswith(BASE_URL + "/") for s in t.sent))
        check("T03", ok,
              "登录→提取→overview 全链路通过；带 Cookie 的请求只发往 %s"
              % BASE_URL)
    except Exception as exc:  # noqa: BLE001
        check("T03", False, "链路失败：%r" % exc)

    # T04：异端口请求发前即拒，无 Cookie 外流。
    t4 = FakeTransport()
    c4 = LoopbackClient(t4, logger)
    c4._session = FAKE_TOKEN  # 仅模拟已登录状态
    try:
        c4._request("GET", "http://127.0.0.1:18768/api/overview",
                    with_cookie=True)
        check("T04", False, "异端口请求未被拒绝")
    except WrongOrigin:
        leaked = [s for s in t4.sent if "18768" in s[1]]
        check("T04", not leaked and not t4.sent,
              "18768 请求发前被拒，已发送记录 0 条，无 Cookie 外流")

    # T05：标准 CookieJar 会把同 host 不同端口也带上 Cookie——证明
    # Cookie 本身不区分端口，客户端必须自己 pin 端口。
    try:
        msg = HTTPMessage()
        msg.add_header("Set-Cookie", MOCK_SET_COOKIE)
        resp = addinfourl(io.BytesIO(b""), msg,
                          BASE_URL + "/api/login", 200)
        jar = CookieJar()
        jar.extract_cookies(
            resp, urllib.request.Request(BASE_URL + "/api/login"))
        req = urllib.request.Request("http://127.0.0.1:18768/api/overview")
        jar.add_cookie_header(req)
        cookie = req.get_header("Cookie")
        check("T05", bool(cookie) and "session=" in cookie,
              "标准 CookieJar 对 127.0.0.1:18768 仍附加 Cookie，"
              "证明 Cookie 不区分端口，客户端必须自 pin 端口")
    except Exception as exc:  # noqa: BLE001
        check("T05", False, "jar 演示失败：%r" % exc)

    # T06：跨 host（localhost）被拒。
    t6 = FakeTransport()
    c6 = LoopbackClient(t6, logger)
    c6._session = FAKE_TOKEN
    try:
        c6._request("GET", "http://localhost:18767/api/overview",
                    with_cookie=True)
        check("T06", False, "localhost 请求未被拒绝")
    except WrongOrigin:
        check("T06", not t6.sent,
              "localhost 被拒（与 127.0.0.1 是不同 host），已发送 0 条")

    # T07：302 重定向到异端口不跟随、不转发 Cookie。
    t7 = FakeTransport()
    c7 = LoopbackClient(t7, logger)
    try:
        c7.login()
        c7.probe_redirect()
        check("T07", False, "302 未被拒绝")
    except RedirectRefused:
        to_other = [s for s in t7.sent if "18768" in s[1]]
        check("T07", not to_other and len(t7.sent) == 2,
              "302 不跟随；异端口请求 0 条；共发送 2 条（登录+探测）")

    # T08：登录 200 但无 Set-Cookie，失败即停止，不发 overview。
    t8 = FakeTransport()
    c8 = LoopbackClient(t8, logger)
    try:
        c8.login_no_cookie()
        check("T08", False, "无 Set-Cookie 未报错")
    except MissingCookie:
        tried = [s for s in t8.sent if s[1].endswith("/api/overview")]
        check("T08", not tried,
              "无 Set-Cookie 即停止；overview 尝试 0 次")

    # T09：旧逻辑复现——L162 报 KeyError；错用非 Set-Cookie 来源
    # 的 token 认证失败。
    try:
        old_buggy_login_read(dict(MOCK_LOGIN_JSON))
        a_ok = False
    except KeyError as exc:
        a_ok = str(exc) == "'token'"
    t9 = FakeTransport()
    c9 = LoopbackClient(t9, logger)
    c9._session = "STALE-PLACEHOLDER"  # 模拟 L65 的错误凭据来源
    try:
        c9.get_overview()
        b_ok = False
    except AuthRejected:
        b_ok = True
    check("T09", a_ok and b_ok,
          "旧逻辑：login[\"token\"] 报 KeyError: 'token'（与 14:35 一致）；"
          "错凭据 overview 返回 401，认证失败")

    # T10：日志不含凭据（捕获的全部日志 + 脱敏过滤器验证）。
    mem = logger._mem_handler.records
    no_leak = all(FAKE_TOKEN not in r for r in mem)
    fmt = RedactingFormatter([FAKE_TOKEN], "%(message)s")
    rec = logging.LogRecord("x", logging.INFO, __file__, 1,
                            "误记测试 %s", (FAKE_TOKEN,), None)
    masked = fmt.format(rec)
    check("T10", no_leak and FAKE_TOKEN not in masked,
          "捕获日志 %d 条均不含凭据；误记值会被过滤器替换为 ***"
          % len(mem))

    # T11：磁盘不含凭据——在临时工作目录跑完整链路，目录内零文件。
    old_cwd = os.getcwd()
    try:
        with tempfile.TemporaryDirectory() as td:
            os.chdir(td)
            t11 = FakeTransport()
            c11 = LoopbackClient(t11, logger)
            c11.login()
            c11.get_overview()
            c11.clear()
            left = []
            for root, _dirs, files in os.walk(td):
                for f in files:
                    left.append(os.path.join(root, f))
            check("T11", not left,
                  "临时工作目录内新建文件 0 个；流程本身不写任何文件")
    finally:
        os.chdir(old_cwd)

    # T12：内存凭据已清理。
    t12 = FakeTransport()
    c12 = LoopbackClient(t12, logger)
    c12.login()
    c12.get_overview()
    c12.clear()
    check("T12", c12._session is None
          and FAKE_TOKEN not in repr(c12.__dict__),
          "clear() 后内存凭据为 None，对象内无凭据残留")
    return results


def main():
    print("S23 A 阶段纯模拟：Set-Cookie 提取及同一回环实例认证")
    print("时间：%s；Python：%s；范围：纯模拟，不触网、不启动服务"
          % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             sys.version.split()[0]))
    print("假凭据仅为占位符；以下输出已脱敏，不含凭据原文。")
    print("-" * 70)
    buf = io.StringIO()
    with redirect_stdout(buf):
        results = run_tests()
    captured = buf.getvalue()
    t13_ok = FAKE_TOKEN not in captured
    sys.stdout.write(captured)
    print("T13 %s：运行输出全文不含凭据原文"
          % ("PASS" if t13_ok else "FAIL"))
    results.append(("T13", t13_ok, "运行输出全文不含凭据原文"))
    passed = sum(1 for _n, ok, _d in results if ok)
    total = len(results)
    print("-" * 70)
    print("汇总：%d/%d 通过；退出码 %d" % (passed, total, 0 if passed == total else 1))
    if passed != total:
        print("失败即停止：存在未通过项，不进入下一阶段。")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
