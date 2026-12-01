#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S23 A4 修订版纯模拟测试：Set-Cookie 提取、同一回环实例认证及 D/E 确定性隔离
================================================================================
修订依据：GT 第三轮 A3 独立复审（2026-12-01 22:27，A3 暂缓签署，
A3 三项原定修订基本通过，但审批门禁和代码实现仍有缺口，须修 3 项）。
本次为 A4 修订，只做技术方案、模拟代码和纯模拟测试。
源码依据：Codex 提交的真实脱敏源码快照（GitHub 固定提交
724910d8a19a631dba3872bf6b3c6c347cbd9fa2，本地
~/workspace/v1.3-phase2/S23-stageA2/，MUSE 已独立复算 SHA-256）：
- app.py 快照 15,222 字节，
  SHA-256 f8d8065c66d428e3783a60746f9da276dfa390bae3b75895cc93938928dfa776
- run_s23_once.py 快照 8,276 字节，
  SHA-256 59be34516366da0ba0839e78cc75f6212294f9596a27c85b3131aba1927565d6
- manifest.csv 533 字节，
  SHA-256 58e98fd762c98ff72362b0c8ee89e610f24fd1b039d33952820bbb56b5d37ac6

快照源码证实的根因（双 bug，见修订版技术调查报告）：
- bug 1：run_s23_once.py L162 误读 login["token"]，登录 JSON 没有顶层
  token（app.py L189-193 只返回 username、role、must_change_password），
  报 KeyError: 'token'（2026-12-01 14:35 的报错点）。
- bug 2：run_s23_once.py L65 发 hdr["Cookie"]="session_token="+token，
  Cookie 名错误；服务端只认名为 session 的 Cookie（app.py L36
  SESSION_COOKIE = "session"；L76-79 _session_token() 只读该名；
  L113 overview 路由用 _session_token()）。只修 bug 1，后续仍 401。
- 另：run_s23_once.py L66-74 全程不读响应头（无 getheader/getheaders），
  Set-Cookie 从一开始就被丢弃。
- app.py L187-188 登录 Cookie 为
  "session=<token>; HttpOnly; SameSite=Lax; Path=/"，
  无 Secure、无 Max-Age、无 Expires、无 Domain（全文件 grep 证实；
  登出 Cookie L200-201 用 Max-Age=0，与登录无关）。
- app.py L57-63 _send_json 每次响应只发一个 Set-Cookie 头
  （单次 send_header 调用），即服务端当前只展示一个 Set-Cookie，
  但客户端仍必须能处理多个（GT P1-1）。
- run_s23_once.py L166-194：overview 成功后依次执行 stop(pair)、
  PRAGMA wal_checkpoint(TRUNCATE)、复制备份、复制恢复库、
  integrity_check、再次启动服务（L192-193）。即该脚本是一次跑完
  认证 + WAL + 备份 + 恢复 + 重启的完整链条，不存在“只跑认证”的开关。

相对 A3（s23_stageA3_simulation.py，26/26）的修订点（GT 第三轮复审 3 项）：
1. P0 E 独立审批凭证：A3 的 run_stage_e() 只验模式 + D 通过标记，
   D 通过标记只能证明 D 曾经通过，不能证明凯哥已批准 E。本修订
   增加独立的 E 审批凭证：字段含 stage=E、instance（绑定本次项目
   实例）、d_marker（绑定 D 通过标记）、approvers（凯哥 + GT 双批准）、
   approved_at、expires_at、approval_id；E 入口必须验证该凭证，
   缺失、过期或不匹配立即拒绝执行 WAL、备份、恢复及 integrity_check；
   --wal-restore 参数本身不能当作审批。新增 T27-T32、T38-T39 证明。
2. P1 D 标记逐项核对：A3 方案文字要求核对 stage/result/marker/
   instance 四项，但展示的 run_stage_e() 代码只查了 marker。本修订
   改为四项全部逐项核对，任一不符即拒绝；补充旧标记重复使用、错误
   实例、标记篡改、无效标记四类测试（T34-T37）；报告与修正方案另
   说明 D 标记不应只是可随意复制的普通 JSON 文件（加固方向，只做
   方案、不落地实现）。
3. P1 MODE 作用域：A3 方案 main() 内赋值的 MODE 是局部变量，
   run_stage_e() 读它会 NameError。本修订改为显式参数传递
   run_stage_e(mode, d_marker, e_approval, now)，不依赖隐式全局
   变量；T33 以旧形状复现 NameError 作对照证明。

证据边界（GT 第三轮复审第五节，本修订必须说清）：本模拟建模的是
MockScriptRun，而不是实际修改后的 run_s23_once.py。39/39 证明的是
模拟客户端逻辑与入口门禁逻辑，不能升级为真实脚本安全验收通过。
真实脚本的 argparse 分发、finally 执行顺序、E 审批机制、真实
overview 字段均尚未实际验证（见报告第二节第 4 项与第八节对照表）。
本模拟只建模登录 + overview 认证与 D/E 入口门禁，不建模 WAL
TRUNCATE、备份、恢复、integrity_check、重启服务的真实执行。
认证验证（D）与 WAL/备份/恢复（E）分属两道独立审批门，本模拟
不跨越、不预设、不提议重跑完整脚本。E 段的 5 个操作只以计数器
建模，模拟内永不执行。

时间标注修正：上轮输出时间 13:51:55 是 UTC（未标注时区），与清单
21:51 CST 是同一时刻、差 8 小时。本修订起运行输出时间统一用
Asia/Shanghai（UTC+8）并明确标注 CST。

本文件不连接任何真实服务，不启动服务，不访问网络，不操作数据库，
不修改任何项目文件。全部使用 mock 对象与内存。只用 Python 标准库。

假凭据声明：本模拟使用的 token 只是占位符 SESSION-TEST-PLACEHOLDER，
不是真实凭据；模拟的运行输出、日志与任何文件均不得出现该值原文
（T13 校验）。源码中出现该常量仅为 mock 构造所需。

运行：python3 -B s23_stageA4_simulation.py
退出码：全部通过为 0，任一失败为 1（失败即停止）。
"""

import io
import logging
import os
import re
import sys
import tempfile
import urllib.request
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from http.client import HTTPMessage
from http.cookies import SimpleCookie
from http.cookiejar import CookieJar
from urllib.parse import urlparse
from urllib.response import addinfourl

# ---------------------------------------------------------------- 固定常量
FAKE_TOKEN = "SESSION-TEST-PLACEHOLDER"
# mock Set-Cookie：快照源码证实的形态（app.py L187-188）：
# session=<token>; HttpOnly; SameSite=Lax; Path=/，无 Secure。
MOCK_SET_COOKIE = "session=%s; HttpOnly; SameSite=Lax; Path=/" % FAKE_TOKEN
MOCK_LOGIN_JSON = {
    "username": "test-user",
    "role": "admin",
    "must_change_password": False,
}
ALLOWED_ORIGIN = ("http", "127.0.0.1", 18767)
BASE_URL = "http://127.0.0.1:18767"
# overview 成功响应的占位契约：真实字段是 db_service.overview_stats()
# 的输出，不在已提供文件里，仍待确认；此处仅以 {"status": "ok"} 占位，
# 并明确标注为占位，不许把占位字段当成真实字段引用。
EXPECTED_OVERVIEW_STATUS = "ok"
# A3 时间统一标注 CST（UTC+8）。
CST = timezone(timedelta(hours=8))
# E 段的 5 个操作（快照 run_s23_once.py L166-194），模拟内只计数、不执行。
E_OPERATIONS = ("wal_checkpoint", "backup_copy", "restore_copy",
                "integrity_check", "restart")
# ---------------------------------------------------------------- A4 P0/P1 常量
# E 审批凭证（A4 P0 设计，见最小修正方案第七节）：D 通过标记不能代替
# E 审批。凭证字段：stage / instance / d_marker / approvers /
# approved_at / expires_at / approval_id。--wal-restore 参数本身不是审批。
E_INSTANCE = "DB18-S23-ISOLATION-20261201"
E_D_MARKER_VALUE = "SAMPLE-MARKER-20261201"  # 隔离样本 marker（模拟占位）
# 审批有效窗口（模拟设定）：批准时刻 22:00 CST，有效至 23:00 CST；
# 窗口外（过期或未生效）一律拒绝。真实窗口由批准文本定。
E_APPROVED_AT = datetime(2026, 12, 1, 22, 0, tzinfo=CST)
E_EXPIRES_AT = datetime(2026, 12, 1, 23, 0, tzinfo=CST)
E_NOW_IN_WINDOW = datetime(2026, 12, 1, 22, 30, tzinfo=CST)
E_NOW_EXPIRED = datetime(2026, 12, 1, 23, 30, tzinfo=CST)
E_APPROVAL_ID = "E-APPROVAL-20261201-001"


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


class SecureRefused(FailStop):
    """带 Secure 的 Cookie 拒绝经明文 HTTP 发送（P0-2）。"""


class AmbiguousCookie(FailStop):
    """重复设置且值不一致：歧义凭据，不可猜（P1-1）。"""


class StageRefused(FailStop):
    """阶段门拒绝：未获批准的阶段入口（A3 P0 D/E 确定性隔离）。"""


# ---------------------------------------------------------------- 凭据提取
def _flag(morsel, name):
    """读 morsel 的布尔标志（Secure / HttpOnly）：存在为真，缺失为假。"""
    try:
        return bool(morsel.get(name))
    except Exception:  # noqa: BLE001
        return False


def _split_merged_set_cookie(value):
    """把一个可能含逗号合并的 Set-Cookie 头值拆成单条 Cookie 串。

    只在逗号后紧跟“Cookie 名=”时才拆分（Expires 日期里的逗号后跟的是
    数字日期、无等号，不会被误拆）。单条 Cookie 不含合并逗号时原样返回。
    已知局限：Cookie 值本身含“, 名=”时会被错切（T02 有损性证明）；
    此时提取失败即停止，不猜（失败即停止）。
    """
    parts = re.split(r",\s*(?=[A-Za-z0-9_\-]+\s*=)", value)
    return [p.strip() for p in parts if p.strip()]


def extract_session_cookie(headers_list):
    """从登录响应头列表提取 session Cookie（A3 修订版，P1 逐条检查）。

    入参是 getheaders() 形态的列表 [(name, value), ...]，逐条解析，
    不用 getheader() 取单个合并串（合并串是有损形态，T02 有对照证明）。

    要求：必须有 Set-Cookie；必须含 session；值非空；每一条 session
    都必须标记 HttpOnly（A3 改：逐条检查，任意一条不满足即停止，
    去掉 A2 的累计 OR 逻辑）；带 Secure 一律拒绝（P0-2，任一条带
    Secure 即拒绝）；重复设置且值不一致一律拒绝（歧义凭据）。
    任一不满足即失败即停止，不猜其他字段、不读 JSON 里的 token。
    """
    raw_values = [v for (k, v) in headers_list
                  if k.lower() == "set-cookie"]
    if not raw_values:
        raise MissingCookie("登录响应缺少 Set-Cookie（失败即停止）")
    session_values = []
    session_secure = False
    all_httponly = True  # A3 改：每一条 session 都必须有 HttpOnly
    session_count = 0
    for raw in raw_values:
        for piece in _split_merged_set_cookie(raw):
            jar = SimpleCookie()
            jar.load(piece)
            morsel = jar.get("session")
            if morsel is None:
                continue
            session_count += 1
            session_values.append(morsel.value)
            if _flag(morsel, "secure"):
                session_secure = True
            if not _flag(morsel, "httponly"):
                all_httponly = False
    if not session_values:
        raise MissingCookie("Set-Cookie 中没有 session（失败即停止）")
    if len(set(session_values)) > 1:
        raise AmbiguousCookie(
            "session 被重复设置且值不一致（失败即停止，不可猜）")
    value = session_values[0]
    if not value:
        raise MissingCookie("session 值为空（失败即停止）")
    if session_secure:
        raise SecureRefused(
            "session 带 Secure，拒绝经明文 HTTP 发送（失败即停止）")
    if not all_httponly:
        raise MissingCookie(
            "存在未标记 HttpOnly 的 session Cookie（逐条检查，"
            "失败即停止；共 %d 条 session）" % session_count)
    return value


def mask_token(value):
    """只显示长度，不显示值。日志与输出一律用此函数。"""
    return "<已脱敏，长度 %d>" % len(value)


# ---------------------------------------------------------------- mock 传输
class FakeResponse:
    """mock 响应：以 getheaders() 列表形态保存响应头（对标 http.client
    的 HTTPResponse.getheaders()，修正后的提取只走该列表）。

    getheader() 按标准库语义实现（A3 修正）：CPython 3.12.3 实测，
    http.client.HTTPResponse.getheader() 把多个同名头的值以 ", "
    合并返回，不是只取首值。A2 的“只取首值、会漏其余头”是错的，
    现予纠正（T02 有对照证明）。"""

    def __init__(self, status, headers_list=None, json_body=None):
        self.status = status
        self.headers_list = list(headers_list or [])
        self.json_body = json_body

    def getheaders(self):
        return list(self.headers_list)

    def getheader(self, name, default=None):
        """对标标准库：多个同名头的值以 ", " 合并返回（T02 对照）。"""
        values = [v for (k, v) in self.headers_list
                  if k.lower() == name.lower()]
        if not values:
            return default
        return ", ".join(values)

    @property
    def headers(self):
        """兼容旧调用：返回合并串（不作提取依据）。"""
        return {"Set-Cookie": self.getheader("Set-Cookie")}


class FakeTransport:
    """mock 传输层：不触网，只记录。并做传输层二次把关：
    非回环源的请求在“发送”前即被拒绝（对应 s23_guard 的审计钩子思路，
    但注意：真实环境的审计钩子装在服务端进程，客户端侧的源检查仍须
    由验收脚本自己做，两层互补，不可互相替代）。

    mock 服务端的认证语义对标快照源码（app.py L76-79、L113）：
    只读名为 session 的 Cookie；session_token 等其他名一律不认。"""

    def __init__(self):
        self.sent = []     # 已“发送”的请求：(method, url, headers)
        self.refused = []  # 被拒绝的尝试：(method, url, reason)

    def _overview_auth(self, headers):
        """对标 app.py L76-79 _session_token()：只取名为 session 的 Cookie。"""
        jar = SimpleCookie()
        jar.load(headers.get("Cookie", ""))
        morsel = jar.get("session")
        return morsel is not None and morsel.value == FAKE_TOKEN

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
            return FakeResponse(200, [("Set-Cookie", MOCK_SET_COOKIE)],
                                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-no-cookie":
            # 用于 T08：登录成功但无 Set-Cookie
            return FakeResponse(200, [], dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-302":
            # 用于 T14：登录接口返回 302
            return FakeResponse(302, [("Location",
                                       "http://127.0.0.1:18768/api/overview")],
                                None)
        if method == "POST" and path == "/api/login-no-session":
            # 用于 T15：有 Set-Cookie，但其中没有 session
            return FakeResponse(200, [("Set-Cookie", "other=xyz; Path=/")],
                                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-no-httponly":
            # 用于 T16：session 缺少 HttpOnly
            return FakeResponse(
                200,
                [("Set-Cookie",
                  "session=%s; SameSite=Lax; Path=/" % FAKE_TOKEN)],
                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-secure":
            # 用于 T17：session 带 Secure（快照源码实际无 Secure，
            # 此为防护性用例：带 Secure 必须拒绝明文发送）
            return FakeResponse(
                200,
                [("Set-Cookie",
                  "session=%s; HttpOnly; Secure; SameSite=Lax; Path=/"
                  % FAKE_TOKEN)],
                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-dup-same":
            # 用于 T18(a)：session 重复设置，值相同
            return FakeResponse(200, [("Set-Cookie", MOCK_SET_COOKIE),
                                      ("Set-Cookie", MOCK_SET_COOKIE)],
                                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-dup-diff":
            # 用于 T18(b)：session 重复设置，值不同（歧义）
            return FakeResponse(
                200,
                [("Set-Cookie", MOCK_SET_COOKIE),
                 ("Set-Cookie",
                  "session=OTHER-PLACEHOLDER; HttpOnly; Path=/")],
                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-dup-httponly-mixed":
            # 用于 T24（A3 新增）：session 重复设置，值相同，但一条
            # 有 HttpOnly、一条没有——逐条检查必须停止。
            return FakeResponse(
                200,
                [("Set-Cookie", MOCK_SET_COOKIE),
                 ("Set-Cookie",
                  "session=%s; SameSite=Lax; Path=/" % FAKE_TOKEN)],
                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-dup-httponly-ok":
            # 用于 T25（A3 新增）：session 重复设置，值相同，两条
            # 都有 HttpOnly——逐条检查通过，全链路通过。
            return FakeResponse(
                200,
                [("Set-Cookie", MOCK_SET_COOKIE),
                 ("Set-Cookie",
                  "session=%s; HttpOnly; Path=/" % FAKE_TOKEN)],
                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-multi":
            # 用于 T02(b)：多头形态——两个 Set-Cookie 头
            return FakeResponse(200, [("Set-Cookie", MOCK_SET_COOKIE),
                                      ("Set-Cookie", "other=xyz; Path=/")],
                                dict(MOCK_LOGIN_JSON))
        if method == "POST" and path == "/api/login-merged":
            # 用于 T02(c)：合并串形态——一个头含逗号合并的两个 Cookie
            return FakeResponse(
                200,
                [("Set-Cookie", MOCK_SET_COOKIE + ", other=xyz; Path=/")],
                dict(MOCK_LOGIN_JSON))
        if method == "GET" and path == "/api/overview":
            if self._overview_auth(headers):
                return FakeResponse(200, {}, {
                    "status": "ok",
                    "db": "kaige_b2b_leads_s23_test.db（模拟）",
                    "mode": "isolation（模拟）",
                })
            return FakeResponse(401, {}, {"error": "未认证（模拟）"})
        if method == "GET" and path == "/api/overview-bad":
            # 用于 T19：overview 返回 200，但授权信息不符合预期。
            # 注意：status 字段形态为占位契约（真实字段待确认，见常量注释）。
            return FakeResponse(200, {}, {"status": "unexpected",
                                          "db": "unknown（模拟）"})
        if method == "GET" and path == "/api/redirect-probe":
            return FakeResponse(302, [("Location",
                                       "http://127.0.0.1:18768/api/overview")],
                                None)
        return FakeResponse(404, {}, {"error": "不存在的地址（模拟）"})


# ---------------------------------------------------------------- 修正后客户端
class LoopbackClient:
    """修正后的验收客户端：只认 Set-Cookie，只走回环源，失败即停止。

    P0-1 落实：login 与 overview 共用同一个安全请求出口 _request()；
    该出口固定协议 http、主机 127.0.0.1、端口 18767 三项全等才发，
    3xx 一律拒绝（不跟随），每次发凭据前重验源。"""

    def __init__(self, transport, logger):
        self._t = transport
        self._log = logger
        self._session = None  # 只放内存，不落盘

    def _check_origin(self, url):
        parts = urlparse(url)
        origin = (parts.scheme, parts.hostname, parts.port or 80)
        if origin != ALLOWED_ORIGIN:
            raise WrongOrigin("拒绝向非允许源发送凭据：%s" % url)

    def _request(self, method, url, with_cookie=False, json_body=None):
        """统一安全请求出口（P0-1）：先验源，再发；3xx 一律不跟随，
        直接失败即停止。login 与 overview 都走这里，不另起旁路。"""
        self._check_origin(url)
        headers = {"Content-Type": "application/json"}
        if with_cookie:
            if not self._session:
                raise NoCredential("无内存凭据，拒绝发送（失败即停止）")
            headers["Cookie"] = "session=" + self._session
        resp = self._t.request(method, url, headers=headers,
                               json_body=json_body)
        if resp.status in (301, 302, 303, 307, 308):
            raise RedirectRefused(
                "收到 %s 重定向到 %s：不跟随，失败即停止"
                % (resp.status,
                   resp.getheader("Location", "?")))
        return resp

    def login(self, path="/api/login", username="test-user"):
        """登录：走统一出口 _request()（P0-1 修正点：A 阶段 login 直接
        调传输层，绕过统一源检查与 3xx 拦截，本修订版已改）。"""
        self._log.info("登录请求：POST %s%s（不记录请求体）",
                       BASE_URL, path)
        resp = self._request(
            "POST", BASE_URL + path, with_cookie=False,
            json_body={"username": username,
                       "password": "SIMULATED-PLACEHOLDER"})
        if resp.status != 200:
            raise FailStop("登录失败：HTTP %s（失败即停止）" % resp.status)
        body = resp.json_body or {}
        # 注意：JSON 里没有 token，不读 body["token"]。
        self._session = extract_session_cookie(resp.getheaders())
        self._log.info(
            "登录成功：HTTP 200；JSON 字段=%s；Set-Cookie 已解析："
            "session 存在，HttpOnly=是，值=%s（不记录原文）",
            sorted(body.keys()), mask_token(self._session))
        return {"username": body.get("username"),
                "role": body.get("role"),
                "must_change_password": body.get("must_change_password")}

    def get_overview(self, path="/api/overview"):
        resp = self._request("GET", BASE_URL + path, with_cookie=True)
        if resp.status != 200:
            raise AuthRejected("overview 认证失败：HTTP %s（失败即停止）"
                               % resp.status)
        body = resp.json_body or {}
        # HTTP 200 ≠ 认证成功：须核对 overview 的授权结果（占位契约，
        # 真实字段待确认，见常量注释）。
        if body.get("status") != EXPECTED_OVERVIEW_STATUS:
            raise AuthRejected(
                "overview 返回 200，但授权信息不符合预期：status=%r"
                "（失败即停止）" % (body.get("status"),))
        self._log.info("overview 返回 HTTP 200，status=%s（模拟）",
                       body.get("status"))
        return body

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


# ---------------------------------------------------------------- D 标记与 E 审批凭证（A4 P0/P1）
def make_d_pass_marker(marker=E_D_MARKER_VALUE, instance=E_INSTANCE,
                       stage="D", result="pass", date="2026-12-01"):
    """D 通过标记对象（A3 方案设计：00-审批与基线/S23认证通过.json，
    由 --auth-only 成功运行写入）。字段与修正方案第七节一致。"""
    return {"stage": stage, "result": result, "marker": marker,
            "instance": instance, "date": date}


def make_e_approval(instance=E_INSTANCE, d_marker=E_D_MARKER_VALUE,
                    approvers=("凯哥", "GT"),
                    approved_at=E_APPROVED_AT, expires_at=E_EXPIRES_AT,
                    stage="E", approval_id=E_APPROVAL_ID):
    """E 独立审批凭证对象（A4 P0 设计，见最小修正方案第七节）。
    由凯哥 + GT 对 E 阶段的明确批准签发，文件置于
    00-审批与基线/S23-E审批.json（方案设计，A 阶段不落地）。"""
    return {"stage": stage, "instance": instance,
            "d_marker": d_marker, "approvers": list(approvers),
            "approved_at": approved_at.isoformat(),
            "expires_at": expires_at.isoformat(),
            "approval_id": approval_id}


def verify_d_marker(d_marker, expected_marker, expected_instance):
    """A4 P1-1：D 通过标记四项逐项核对——stage / result / marker /
    instance，任一不符即拒绝（A3 代码只查了 marker，现予统一）。
    返回 True 表示四项全过。"""
    if not isinstance(d_marker, dict):
        raise StageRefused("D 通过标记无效：不是标记对象（失败即停止）")
    if d_marker.get("stage") != "D":
        raise StageRefused("D 通过标记 stage 不是 D：%r（失败即停止）"
                           % (d_marker.get("stage"),))
    if d_marker.get("result") != "pass":
        raise StageRefused("D 通过标记 result 不是 pass：%r（失败即停止）"
                           % (d_marker.get("result"),))
    if d_marker.get("marker") != expected_marker:
        raise StageRefused("D 通过标记 marker 与本次运行不一致"
                           "（失败即停止）")
    if d_marker.get("instance") != expected_instance:
        raise StageRefused("D 通过标记 instance 与本次项目实例不一致"
                           "（失败即停止）")
    return True


def verify_e_approval(approval, expected_instance, expected_d_marker, now):
    """A4 P0：E 独立审批凭证验证。--wal-restore 参数本身不是审批。
    缺失、过期或不匹配立即拒绝执行 WAL、备份、恢复及 integrity_check。"""
    if not isinstance(approval, dict):
        raise StageRefused("E 审批凭证缺失：无 E 审批，拒绝执行 "
                           "WAL/备份/恢复（失败即停止）")
    if approval.get("stage") != "E":
        raise StageRefused("E 审批凭证 stage 不是 E：%r（失败即停止）"
                           % (approval.get("stage"),))
    if approval.get("instance") != expected_instance:
        raise StageRefused("E 审批凭证绑定的实例与本次项目实例不一致"
                           "（失败即停止）")
    if approval.get("d_marker") != expected_d_marker:
        raise StageRefused("E 审批凭证绑定的 D 通过标记与本次运行不一致"
                           "（失败即停止）")
    approvers = approval.get("approvers") or []
    if "凯哥" not in approvers or "GT" not in approvers:
        raise StageRefused("E 审批凭证批准人不全：须凯哥 + GT 双批准"
                           "（失败即停止）")
    if not approval.get("approval_id"):
        raise StageRefused("E 审批凭证缺少 approval_id（失败即停止）")
    try:
        approved_at = datetime.fromisoformat(approval.get("approved_at"))
        expires_at = datetime.fromisoformat(approval.get("expires_at"))
    except Exception:  # noqa: BLE001
        raise StageRefused("E 审批凭证批准时间无法解析（失败即停止）")
    if now < approved_at or now >= expires_at:
        raise StageRefused("E 审批凭证不在有效窗口内（过期或未生效，"
                           "失败即停止）")
    return True


def _old_shape_run_stage_e():
    """复现 A3 方案原文的 MODE 作用域缺陷（GT P1-2 对照证明）：
    main() 内局部 MODE，run_stage_e() 读模块全局 MODE——本模块无
    全局 MODE，调用即报 NameError。仅用于 T33 对照证明，不在任何
    正常路径调用。"""
    if MODE != "wal-restore":  # noqa: F821 — 故意复现，无全局 MODE
        raise StageRefused("E 入口要求 --wal-restore")
    return "old-shape"


# ---------------------------------------------------------------- D/E 入口模式（A3 P0 确定性隔离）
class MockScriptRun:
    """模拟修正后 run_s23_once.py 的入口模式（A4 设计，见最小修正方案）。

    --auth-only（D）：认证通过后即正常退出，E 段不可达；
    --wal-restore（E）：独立入口，须 D 通过标记（四项逐项核对）+
    E 独立审批凭证（A4 P0）双重门禁；
    无 flag：拒绝运行，不设默认全链条。
    E 段的 5 个操作（快照 L166-194：stop 后的 WAL TRUNCATE、复制备份、
    复制恢复库、integrity_check、再次启动）只以计数器建模，
    模拟内永不执行真实操作。
    A4 改（GT P1-2）：mode 不再是类内隐式状态供 run_stage_e() 自由
    读取——run_stage_e(mode, d_marker, e_approval, now) 要求 mode
    作显式参数传递，与修正方案的 run_stage_e(mode, d, db, marker,
    expected, e_approval) 签名一致（模拟以 d_marker / e_approval /
    now 建模 d、db、marker、expected、e_approval 的门禁部分）。"""

    def __init__(self, transport, logger, mode, d_marker=None,
                 e_approval=None, now=None):
        self._t = transport
        self._log = logger
        self.mode = mode  # "auth-only" / "wal-restore" / None
        self.d_marker = d_marker
        self.e_approval = e_approval
        self.now = now if now is not None else E_NOW_IN_WINDOW
        self.counters = {op: 0 for op in E_OPERATIONS}
        self.e_entry_invocations = 0
        self.baseline_checked = False

    def _e_op(self, name):
        # 仅计数，不执行任何真实操作（模拟内 E 操作永不执行）。
        self.counters[name] += 1

    def check_formal_baseline(self):
        """建模 finally 块的正式库基线核对（两种模式共有，见快照
        L195-202：恢复配置、核对正式库前后一致）。"""
        self.baseline_checked = True

    def run_auth_only(self, client):
        """建模 --auth-only：登录 + overview，校验通过后即 return，
        代码结构上绝不进入 E 段（本函数内无任何 E 调用点；
        finally 块只做实例停止与正式库基线核对）。"""
        if self.mode != "auth-only":
            raise StageRefused("--auth-only 入口要求 mode=auth-only，"
                               "当前 mode=%r" % (self.mode,))
        try:
            client.login()
            client.get_overview()
            client.clear()
        finally:
            self.check_formal_baseline()
        self._log.info("S23 AUTH PASS：认证验证通过，正常退出；"
                       "WAL/备份/恢复未执行（模拟）")
        return {"auth": "pass"}

    def run_stage_e(self, mode, d_marker, e_approval, now):
        """建模 --wal-restore 独立入口的门禁（只建模门，不执行操作）。
        A4 改（GT P1-2）：mode 作显式参数，不读任何隐式全局变量。
        纵深防御：函数首行依次自检——模式、D 通过标记四项逐项核对
        （A4 P1-1）、E 独立审批凭证（A4 P0），任一不满足即拒绝。
        --wal-restore 参数本身不是审批：无 E 审批凭证即拒绝。
        门全开时模拟只记录“入口已到达”，不执行任何 E 操作——
        真实执行须单独批准，A 阶段模拟永不执行 WAL/备份/恢复。"""
        self.e_entry_invocations += 1
        if mode != "wal-restore":
            raise StageRefused("E 入口要求 --wal-restore，当前 mode=%r"
                               % (mode,))
        verify_d_marker(d_marker, E_D_MARKER_VALUE, E_INSTANCE)
        verify_e_approval(e_approval, E_INSTANCE, E_D_MARKER_VALUE, now)
        self._log.info("E 入口已到达（模拟）：门禁全开，但不执行任何 E 操作")
        return "entered-but-not-executed"

    def main_entry(self, client):
        """建模修正后 main() 的入口分发：无 flag 即拒绝，
        不设默认全链条（原脚本无 flag 即跑完整链条，是 GT 新增 P0
        禁止的根源）。A4 改：mode 以显式参数传给 run_stage_e()，
        不依赖隐式全局变量。"""
        if self.mode == "auth-only":
            return self.run_auth_only(client)
        if self.mode == "wal-restore":
            return self.run_stage_e(self.mode, self.d_marker,
                                    self.e_approval, self.now)
        raise StageRefused("未指定模式：须显式 --auth-only 或 "
                           "--wal-restore，不设默认全链条")


# ---------------------------------------------------------------- 旧逻辑复现
def old_buggy_login_read(login_json):
    """复现 run_s23_once.py L162：误读 login["token"]
    （2026-12-01 14:35 的报错点）。"""
    return login_json["token"]


def old_buggy_cookie_header(token):
    """复现 run_s23_once.py L65：错发 Cookie 名 session_token
    （服务端只认 session，快照 app.py L36、L76-79 证实）。"""
    return "session_token=" + token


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
    logger = logging.getLogger("s23_stageA4")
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
    # （快照证实：app.py L189-193 只返回三字段。）
    body = dict(MOCK_LOGIN_JSON)
    check("T01", set(body.keys()) == {"username", "role",
                                      "must_change_password"}
          and "token" not in body,
          "登录 JSON 字段=%s，无顶层 token（快照 app.py L189-193 证实）"
          % sorted(body.keys()))

    # T02（A3 修订）：Set-Cookie 提取覆盖三种形态（P1-1），并纠正 A2 的
    # getheader 对照。标准库语义（CPython 3.12.3 实测，
    # http.client.HTTPResponse.getheader 源码）：
    # “多个同名头的值以 ', ' 合并返回”，不是只取首值。
    try:
        single = extract_session_cookie([("Set-Cookie", MOCK_SET_COOKIE)])
        multi = extract_session_cookie(
            [("Set-Cookie", MOCK_SET_COOKIE),
             ("Set-Cookie", "other=xyz; Path=/")])
        merged = extract_session_cookie(
            [("Set-Cookie", MOCK_SET_COOKIE + ", other=xyz; Path=/")])
        # (a) getheader() 合并语义对照：多头合并为一个 ", " 连接的串。
        resp_multi = FakeResponse(
            200, [("Set-Cookie", MOCK_SET_COOKIE),
                  ("Set-Cookie", "other=xyz; Path=/")], None)
        merged_value = resp_multi.getheader("Set-Cookie")
        merge_ok = merged_value == MOCK_SET_COOKIE + ", other=xyz; Path=/"
        # (b) 合并串在正常形态下仍可恢复 session 值（故“合并串一定漏值”
        # 也不成立），但合并串是有损形态：
        # (c) 有损性证明：值含逗号时，合并串经拆分会错切——真值
        # "AB, CD=EF" 被截成 "AB"，HttpOnly 归属丢失（实测）。
        lossy_merged = ("session=AB, CD=EF; HttpOnly; Path=/, "
                        "other=xyz; Path=/")
        lossy_jar = SimpleCookie()
        for piece in _split_merged_set_cookie(lossy_merged):
            lossy_jar.load(piece)
        lossy_m = lossy_jar.get("session")
        lossy_proven = (lossy_m is not None and lossy_m.value == "AB"
                        and not _flag(lossy_m, "httponly"))
        ok = (single == FAKE_TOKEN and multi == FAKE_TOKEN
              and merged == FAKE_TOKEN and merge_ok and lossy_proven)
        check("T02", ok,
              "单头/多头/合并串三形态均提取成功；getheader() 按标准库语义"
              "以 ', ' 合并返回（A2‘只取首值、会漏其余头’是错的，现予"
              "纠正）；合并串在正常形态下可恢复值，但是有损形态——值含"
              "逗号时被错切（真值 AB, CD=EF → 截成 AB、HttpOnly 丢失），"
              "故提取与属性检查必须走 getheaders() 列表")
    except Exception as exc:  # noqa: BLE001
        check("T02", False, "提取失败：%r" % exc)

    # T03：完整链路——登录与 overview 共用统一出口；带 Cookie 的请求
    # 只发往回环实例。
    t = FakeTransport()
    c = LoopbackClient(t, logger)
    try:
        info = c.login()
        ov = c.get_overview()
        sent_overview = [s for s in t.sent
                         if s[1] == BASE_URL + "/api/overview"]
        ok = (info["username"] == "test-user"
              and ov.get("status") == "ok"
              and len(t.sent) == 2
              and len(sent_overview) == 1
              and sent_overview[0][2].get("Cookie") == "session=" + FAKE_TOKEN
              and all(s[1].startswith(BASE_URL + "/") for s in t.sent))
        check("T03", ok,
              "登录→提取→overview 全链路通过；共用统一出口；"
              "带 Cookie 的请求只发往 %s" % BASE_URL)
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
        c8.login(path="/api/login-no-cookie")
        check("T08", False, "无 Set-Cookie 未报错")
    except MissingCookie:
        tried = [s for s in t8.sent if s[1].endswith("/api/overview")]
        check("T08", not tried,
              "无 Set-Cookie 即停止；overview 尝试 0 次")

    # T09：旧逻辑复现——L162 报 KeyError；L65 的 session_token 错名
    # 被服务端 401 拒绝（快照 app.py L36、L76-79 证实只认 session）。
    try:
        old_buggy_login_read(dict(MOCK_LOGIN_JSON))
        a_ok = False
    except KeyError as exc:
        a_ok = str(exc) == "'token'"
    # mock 服务端的 request() 返回响应对象（不抛错），按状态码判定：
    t9b = FakeTransport()
    r9 = t9b.request("GET", BASE_URL + "/api/overview",
                     headers={"Cookie": old_buggy_cookie_header(FAKE_TOKEN)})
    b_ok = (r9.status == 401)
    check("T09", a_ok and b_ok,
          "旧逻辑：login[\"token\"] 报 KeyError: 'token'（与 14:35 一致）；"
          "L65 的 Cookie: session_token=<值> 被服务端 401 拒绝")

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

    # T14：登录接口返回 302（P1-2 新增）：统一出口拒绝，不跟随；
    # 无凭据存入内存，overview 尝试 0 次。
    t14 = FakeTransport()
    c14 = LoopbackClient(t14, logger)
    try:
        c14.login(path="/api/login-302")
        check("T14", False, "登录 302 未被拒绝")
    except RedirectRefused:
        tried = [s for s in t14.sent if s[1].endswith("/api/overview")]
        check("T14", c14._session is None and not tried,
              "登录 302 不跟随；凭据未存入内存；overview 尝试 0 次")

    # T15：登录响应有 Set-Cookie 但其中没有 session（P1-2 新增）：
    # 失败即停止，overview 尝试 0 次。
    t15 = FakeTransport()
    c15 = LoopbackClient(t15, logger)
    try:
        c15.login(path="/api/login-no-session")
        check("T15", False, "无 session 未报错")
    except MissingCookie:
        tried = [s for s in t15.sent if s[1].endswith("/api/overview")]
        check("T15", not tried,
              "Set-Cookie 无 session 即停止；overview 尝试 0 次")

    # T16：Cookie 缺少 HttpOnly（P1-2 新增）：失败即停止。
    t16 = FakeTransport()
    c16 = LoopbackClient(t16, logger)
    try:
        c16.login(path="/api/login-no-httponly")
        check("T16", False, "缺 HttpOnly 未报错")
    except MissingCookie:
        tried = [s for s in t16.sent if s[1].endswith("/api/overview")]
        check("T16", c16._session is None and not tried,
              "session 缺 HttpOnly 即停止；overview 尝试 0 次")

    # T17：Cookie 带 Secure（P1-2 新增，P0-2 落实）：拒绝经明文 HTTP
    # 发送；无凭据存入内存；已发送的请求均不带 Cookie 头。
    t17 = FakeTransport()
    c17 = LoopbackClient(t17, logger)
    try:
        c17.login(path="/api/login-secure")
        check("T17", False, "带 Secure 的 Cookie 未被拒绝")
    except SecureRefused:
        carried = [s for s in t17.sent if "Cookie" in s[2]]
        check("T17", c17._session is None and not carried,
              "带 Secure 的 Cookie 拒绝明文发送；已发送请求均不带 Cookie")

    # T18：Cookie 被重复设置（P1-2 新增，P1-1 落实）：
    # (a) 值相同可接受，全链路通过；(b) 值不同为歧义凭据，失败即停止。
    t18a = FakeTransport()
    c18a = LoopbackClient(t18a, logger)
    try:
        c18a.login(path="/api/login-dup-same")
        ov18 = c18a.get_overview()
        a_ok = ov18.get("status") == "ok"
    except Exception as exc:  # noqa: BLE001
        a_ok = False
    try:
        extract_session_cookie(
            [("Set-Cookie", MOCK_SET_COOKIE),
             ("Set-Cookie", "session=OTHER-PLACEHOLDER; HttpOnly; Path=/")])
        b_ok = False
    except AmbiguousCookie:
        b_ok = True
    check("T18", a_ok and b_ok,
          "重复设置值相同可接受（全链路通过）；值不同即歧义凭据、"
          "失败即停止")

    # T19：overview 返回 200，但授权信息不符合预期（P1-2 新增）：
    # HTTP 200 ≠ 认证成功，失败即停止。
    t19 = FakeTransport()
    c19 = LoopbackClient(t19, logger)
    try:
        c19.login()
        c19.get_overview(path="/api/overview-bad")
        check("T19", False, "授权信息不符预期未被拒绝")
    except AuthRejected:
        check("T19", True,
              "overview 200 但 status 不符预期即停止（占位契约，"
              "真实字段待确认）")

    # T20（A3 新增，P0 D/E 确定性隔离）：--auth-only 全流程——
    # D 成功后正常退出，E 入口调用 0 次，5 个 E 操作计数器全 0，
    # 正式库基线核对已执行，内存凭据已清理。
    t20 = FakeTransport()
    c20 = LoopbackClient(t20, logger)
    run20 = MockScriptRun(t20, logger, mode="auth-only")
    try:
        result20 = run20.main_entry(c20)
        ok = (result20 == {"auth": "pass"}
              and run20.e_entry_invocations == 0
              and all(v == 0 for v in run20.counters.values())
              and run20.baseline_checked
              and c20._session is None
              and len(t20.sent) == 2)
        check("T20", ok,
              "--auth-only：D 成功后正常退出；E 入口调用 0 次；"
              "E 操作计数器全 0（wal/备份/恢复/integrity/重启）；"
              "正式库基线核对已执行；共发送 2 条请求（登录+overview）")
    except Exception as exc:  # noqa: BLE001
        check("T20", False, "失败：%r" % exc)

    # T21（A3 新增，P0 纵深防御；A4 改显式 mode 参数）：--auth-only
    # 模式下直接调用 E 入口，E 函数首行自检模式即拒绝，计数器全 0。
    run21 = MockScriptRun(FakeTransport(), logger, mode="auth-only")
    try:
        run21.run_stage_e("auth-only", make_d_pass_marker(),
                          make_e_approval(), E_NOW_IN_WINDOW)
        check("T21", False, "E 入口在 auth-only 模式下未被拒绝")
    except StageRefused:
        check("T21", run21.e_entry_invocations == 1
              and all(v == 0 for v in run21.counters.values()),
              "E 函数首行自检模式：auth-only 下直接调用 E 入口即拒绝；"
              "E 操作计数器全 0")

    # T22（A3 新增，P0；A4 改显式参数）：--wal-restore 但无 D 通过
    # 标记，E 入口拒绝。
    run22 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=None, e_approval=None)
    try:
        run22.run_stage_e("wal-restore", None, None, E_NOW_IN_WINDOW)
        check("T22", False, "无 D 标记的 E 入口未被拒绝")
    except StageRefused:
        check("T22", all(v == 0 for v in run22.counters.values()),
              "--wal-restore 无 D 通过标记：E 入口拒绝；E 操作计数器全 0")

    # T23（A3 新增，P0；A4 改：门禁全开须 D 标记 + E 审批双全）：
    # --wal-restore + 有效 D 标记 + 有效 E 审批，入口记录 1 次，
    # 但 E 操作计数器仍全 0——模拟只建模门禁，不执行 WAL/备份/恢复
    # （真实执行须单独批准）。
    run23 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval())
    try:
        entered = run23.run_stage_e("wal-restore", make_d_pass_marker(),
                                    make_e_approval(), E_NOW_IN_WINDOW)
        check("T23", entered == "entered-but-not-executed"
              and run23.e_entry_invocations == 1
              and all(v == 0 for v in run23.counters.values()),
              "门禁全开：E 入口记录 1 次；E 操作计数器仍全 0——"
              "模拟只建模门禁，不执行 WAL/备份/恢复")
    except Exception as exc:  # noqa: BLE001
        check("T23", False, "失败：%r" % exc)

    # T24（A3 新增，P1 逐条检查）：重复 Cookie 属性不一致——
    # 值相同，一条有 HttpOnly、一条没有，必须停止（A2 的累计 OR
    # 逻辑会漏过，本修订已改）。
    t24 = FakeTransport()
    c24 = LoopbackClient(t24, logger)
    try:
        c24.login(path="/api/login-dup-httponly-mixed")
        check("T24", False, "属性不一致未报错")
    except MissingCookie:
        tried = [s for s in t24.sent if s[1].endswith("/api/overview")]
        check("T24", c24._session is None and not tried,
              "重复 Cookie 一条有 HttpOnly、一条没有：逐条检查即停止；"
              "overview 尝试 0 次")

    # T25（A3 新增，P1 逐条检查的回归对照）：重复 Cookie 两条都有
    # HttpOnly、同值，接受，全链路通过。
    t25 = FakeTransport()
    c25 = LoopbackClient(t25, logger)
    try:
        c25.login(path="/api/login-dup-httponly-ok")
        ov25 = c25.get_overview()
        check("T25", ov25.get("status") == "ok",
              "重复 Cookie 两条都有 HttpOnly、同值：接受，全链路通过")
    except Exception as exc:  # noqa: BLE001
        check("T25", False, "失败：%r" % exc)

    # T26（A3 新增，P0）：无 flag 即拒绝运行，不设默认全链条；
    # 0 条请求发送（原脚本无 flag 即跑完整链条，是 GT 新增 P0
    # 禁止的根源）。
    t26 = FakeTransport()
    c26 = LoopbackClient(t26, logger)
    run26 = MockScriptRun(t26, logger, mode=None)
    try:
        run26.main_entry(c26)
        check("T26", False, "无 flag 未被拒绝")
    except StageRefused:
        check("T26", not t26.sent and not t26.refused,
              "无 flag：拒绝运行；已发送 0 条，无 Cookie 外流")

    # ---- A4 新增测试 T27-T39（GT 第三轮复审 3 项）----

    # T27（A4 P0）：有 D 标记、无 E 审批 → 拒绝。--wal-restore 参数
    # 本身不是审批；D 通过标记不能代替 E 审批。
    run27 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(), e_approval=None)
    try:
        run27.run_stage_e("wal-restore", make_d_pass_marker(), None,
                          E_NOW_IN_WINDOW)
        check("T27", False, "无 E 审批的 E 入口未被拒绝")
    except StageRefused:
        check("T27", all(v == 0 for v in run27.counters.values()),
              "有 D 标记、无 E 审批：拒绝；--wal-restore 参数本身不是审批；"
              "E 操作计数器全 0")

    # T28（A4 P0）：E 审批绑定错误实例 → 拒绝。
    run28 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval(
                              instance="DB18-S23-ISOLATION-OTHER"))
    try:
        run28.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_e_approval(
                              instance="DB18-S23-ISOLATION-OTHER"),
                          E_NOW_IN_WINDOW)
        check("T28", False, "错误实例的 E 审批未被拒绝")
    except StageRefused:
        check("T28", all(v == 0 for v in run28.counters.values()),
              "E 审批绑定错误实例：拒绝；E 操作计数器全 0")

    # T29（A4 P0）：E 审批绑定错误 D 标记 → 拒绝。
    run29 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval(
                              d_marker="SAMPLE-MARKER-OTHER"))
    try:
        run29.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_e_approval(d_marker="SAMPLE-MARKER-OTHER"),
                          E_NOW_IN_WINDOW)
        check("T29", False, "错误 D 标记的 E 审批未被拒绝")
    except StageRefused:
        check("T29", all(v == 0 for v in run29.counters.values()),
              "E 审批绑定错误 D 标记：拒绝；E 操作计数器全 0")

    # T30（A4 P0）：审批凭证失效（过期）→ 拒绝。
    run30 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval(),
                          now=E_NOW_EXPIRED)
    try:
        run30.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_e_approval(), E_NOW_EXPIRED)
        check("T30", False, "过期 E 审批未被拒绝")
    except StageRefused:
        check("T30", all(v == 0 for v in run30.counters.values()),
              "审批凭证过期（23:30 已过 23:00 有效期）：拒绝；"
              "E 操作计数器全 0")

    # T31（A4 P0）：D 和 E 审批全部有效 → 仅证明可以通过门禁，
    # 仍不执行真实 E 操作（入口记录 1 次，计数器全 0）。
    run31 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval())
    try:
        entered31 = run31.run_stage_e("wal-restore", make_d_pass_marker(),
                                      make_e_approval(), E_NOW_IN_WINDOW)
        check("T31", entered31 == "entered-but-not-executed"
              and run31.e_entry_invocations == 1
              and all(v == 0 for v in run31.counters.values()),
              "D 和 E 审批全部有效：仅证明可以通过门禁；E 操作计数器仍"
              "全 0，仍不执行真实 E 操作")
    except Exception as exc:  # noqa: BLE001
        check("T31", False, "失败：%r" % exc)

    # T32（A4 P0，任务书明确要求）：auth-only 成功后 E 操作计数器为零；
    # auth-only 全程不查 E 审批（E 审批缺失也不影响 D）。
    t32 = FakeTransport()
    c32 = LoopbackClient(t32, logger)
    run32 = MockScriptRun(t32, logger, mode="auth-only",
                          d_marker=None, e_approval=None)
    try:
        result32 = run32.main_entry(c32)
        check("T32", result32 == {"auth": "pass"}
              and run32.e_entry_invocations == 0
              and all(v == 0 for v in run32.counters.values())
              and run32.baseline_checked
              and c32._session is None,
              "auth-only 成功后 E 操作计数器为零；auth-only 不查 E 审批；"
              "正式库基线核对已执行")
    except Exception as exc:  # noqa: BLE001
        check("T32", False, "失败：%r" % exc)

    # T33（A4 P1-2 MODE 作用域）：(a) 旧形状复现 NameError——A3 方案
    # 原文 main() 内局部 MODE、run_stage_e() 读全局 MODE，本模块无
    # 全局 MODE，调用即报 NameError（GT 的判断成立）；(b) 新形状显式
    # 传 mode="auth-only" 即拒绝；(c) 显式传 mode="wal-restore" 且门禁
    # 全开即进入（仍不执行 E 操作）。
    try:
        _old_shape_run_stage_e()
        old_ok = False
    except NameError:
        old_ok = True
    except Exception:  # noqa: BLE001
        old_ok = False
    no_global_mode = "MODE" not in globals()
    run33b = MockScriptRun(FakeTransport(), logger, mode="auth-only")
    try:
        run33b.run_stage_e("auth-only", make_d_pass_marker(),
                           make_e_approval(), E_NOW_IN_WINDOW)
        explicit_refused = False
    except StageRefused:
        explicit_refused = True
    run33c = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_e_approval())
    try:
        entered33 = run33c.run_stage_e("wal-restore", make_d_pass_marker(),
                                       make_e_approval(), E_NOW_IN_WINDOW)
        explicit_ok = (entered33 == "entered-but-not-executed"
                       and all(v == 0 for v in run33c.counters.values()))
    except Exception:  # noqa: BLE001
        explicit_ok = False
    check("T33", old_ok and no_global_mode and explicit_refused
          and explicit_ok,
          "旧形状调用报 NameError（本模块无全局 MODE）；新形状显式传参："
          "mode=auth-only 即拒绝，mode=wal-restore 门禁全开即进入、"
          "E 操作计数器仍全 0")

    # T34（A4 P1-1）：旧标记重复使用 → 拒绝。marker 值按运行唯一，
    # 上一轮运行的旧 marker 与本次运行期望值不一致。
    try:
        verify_d_marker(make_d_pass_marker(
            marker="SAMPLE-MARKER-20261130-RUN1"),
            E_D_MARKER_VALUE, E_INSTANCE)
        check("T34", False, "旧标记重复使用未被拒绝")
    except StageRefused:
        check("T34", True,
              "旧标记重复使用：marker 与本次运行不一致，拒绝")

    # T35（A4 P1-1）：D 标记绑定错误实例 → 拒绝。
    try:
        verify_d_marker(make_d_pass_marker(
            instance="DB18-S23-ISOLATION-OTHER"),
            E_D_MARKER_VALUE, E_INSTANCE)
        check("T35", False, "错误实例的 D 标记未被拒绝")
    except StageRefused:
        check("T35", True, "D 标记 instance 与本次项目实例不一致，拒绝")

    # T36（A4 P1-1）：标记篡改 → 拒绝（result 被改为 fail；stage 被
    # 改为 X，两种子情形均拒绝）。
    tampered = 0
    try:
        verify_d_marker(make_d_pass_marker(result="fail"),
                        E_D_MARKER_VALUE, E_INSTANCE)
    except StageRefused:
        tampered += 1
    try:
        verify_d_marker(make_d_pass_marker(stage="X"),
                        E_D_MARKER_VALUE, E_INSTANCE)
    except StageRefused:
        tampered += 1
    check("T36", tampered == 2,
          "标记篡改：result=fail 与 stage=X 两种子情形均拒绝")

    # T37（A4 P1-1）：无效标记 → 拒绝（None；缺字段的空对象）。
    invalid = 0
    try:
        verify_d_marker(None, E_D_MARKER_VALUE, E_INSTANCE)
    except StageRefused:
        invalid += 1
    try:
        verify_d_marker({}, E_D_MARKER_VALUE, E_INSTANCE)
    except StageRefused:
        invalid += 1
    check("T37", invalid == 2,
          "无效标记：None 与缺字段空对象均拒绝")

    # T38（A4 P0）：E 审批批准人不全（只有凯哥，缺 GT）→ 拒绝。
    run38 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval(approvers=("凯哥",)))
    try:
        run38.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_e_approval(approvers=("凯哥",)),
                          E_NOW_IN_WINDOW)
        check("T38", False, "批准人不全的 E 审批未被拒绝")
    except StageRefused:
        check("T38", all(v == 0 for v in run38.counters.values()),
              "E 审批批准人不全（缺 GT）：拒绝；E 操作计数器全 0")

    # T39（A4 P0）：E 审批 stage 字段错误（stage=D）→ 拒绝。
    run39 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_e_approval(stage="D"))
    try:
        run39.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_e_approval(stage="D"), E_NOW_IN_WINDOW)
        check("T39", False, "stage 错误的 E 审批未被拒绝")
    except StageRefused:
        check("T39", all(v == 0 for v in run39.counters.values()),
              "E 审批 stage 不是 E：拒绝；E 操作计数器全 0")

    return results


def main():
    print("S23 A4 修订版纯模拟：Set-Cookie 提取、同一回环实例认证及 D/E 确定性隔离")
    print("时间：%s CST；Python：%s；范围：纯模拟，不触网、不启动服务"
          % (datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
             sys.version.split()[0]))
    print("依据：快照源码（提交 724910d8）；假凭据仅为占位符；"
          "以下输出已脱敏，不含凭据原文。")
    print("范围声明：本模拟只建模登录 + overview 与 D/E 入口门禁，"
          "不建模 WAL/备份/恢复的真实执行；D/E 各有各的批，不自动跨越。"
          "模拟建模的是 MockScriptRun，不是真实修改后的脚本；"
          "39/39 不能升级为真实脚本安全验收通过。")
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
