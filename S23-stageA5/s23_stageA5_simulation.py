#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S23 A5 修订版纯模拟测试：Set-Cookie 提取、同一回环实例认证及 D/E 确定性隔离
================================================================================
修订依据：GT 第四轮 A4 独立复审（2026-12-01 22:34–22:38 之间，A4 暂缓签署，
A4 三项原定修订方向基本正确，但 E 审批凭证存在 P0 实质缺口，须修 2 项）。
本次为 A5 修订，只做技术方案、模拟代码和纯模拟测试。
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

相对 A4（s23_stageA4_simulation.py，39/39）的修订点（两轮 GT 审查，共 5 项）：
- 依据一：GT 第四轮 A4 独立复审（LED 对话，2026-12-01 22:34–22:38，
  A4 暂缓签署，A4 固定提交 99e71284——GT 文中误写作出台账提交
  86477ea4，该提交当时是仓库 HEAD、树里含 A4 五份文件，读到的内容
  是对的，实质结论不受影响；本修订引用 A4 固定提交一律写 99e71284）：
1. P0 E 审批真实性：A4 的 verify_e_approval() 只检查 JSON 里的
   approvers、approval_id 等字段，改 JSON 就能冒充双批准，不是真正
   的双人审批认证。本修订改为真正可验证的双人独立签名审批：凯哥、
   GT 各持一把 Ed25519 私钥（离线持有，永不上测试机、永不进项目
   目录、永不由待执行脚本生成）；每份批准的规范载荷（stage、instance、
   d_marker、run_id、approval_id、approved_at、expires_at、approver）
   由批准人各自签名；E 入口只用基线公钥验证两份签名及其内容完整性，
   任意一份缺失、过期、无效、重复使用或内容不匹配，立即拒绝。
   新增 T40–T49 证明。选用 Ed25519 的理由与 HMAC 的局限、密钥管理、
   撤销、重复使用及时间回拨风险见修订版技术调查报告第三节。
2. P1 expected 参数统一：A4 方案 run_stage_e() 虽然接收 expected，
   内部调用 verify_d_marker / verify_e_approval 时仍传模块级
   INSTANCE，没有用收到的 expected。本修订改为内部一律用函数已收到
   的显式 expected（ExpectedContext），统一所有调用及测试；新增 T49
   证明 expected 与实际实例不一致即拒绝。
- 依据二：GT 第二轮独立技术审查（用户 2026-12-01 22:47 直接贴回，
  存档 GT-A4第二轮独立技术审查-2026-12-01.md；轮次叫法与 LED 对话内
  第四轮不一致，以用户最新贴回为准，A5 完成后交 GT 第四轮独立审查）：
3. P0-2 D/E 两次独立运行 marker 一致性（核实属实）：快照
   run_s23_once.py L15 import uuid、L151 marker="S23-"+uuid.uuid4().hex，
   每次运行生成新随机标记；该 marker 是隔离样本行的唯一键（L157-159
   写入测试库，L187 从恢复库重读比对）。A4 要求 E 拿当前 marker 与 D
   保存的 marker 比较，但 E 作为独立进程重跑会生成新 marker，验证
   必然失败——设计存在逻辑冲突。本修订：marker 只在 D 运行生成一次，
   随 D 通过标记文件（S23认证通过.json）传递给 E；E 只从文件加载，
   永不为验证生成自己的 marker；另加运行实例标识 run_id（三方绑定：
   D 标记文件、E 审批签名、期望上下文）与样本绑定（E 用 D 的 marker
   重读恢复库样本行，与 D 证据比对）。新增 T50–T54 证明，其中 T50
   用两个独立 MockScriptRun 对象、只传 JSON 字符串，建模两进程。
4. P0-3 D PASS 标记写入时机（核实属实）：A4 修正方案参考实现
   L330-334 在 try 内先写标记（save_d_pass_marker 后 return 0），
   finally（L340-346）才做停实例、恢复配置、正式库前后对账；若
   finally 对账失败，磁盘上已留下 result=pass 的错误标记。本修订
   改为全部清理与对账成功之后才写 PASS 标记（标记写在 try/finally
   块之后，finally 抛错则标记写不到；写标记本身用临时文件 + 原子
   改名，写失败不留有效标记；已存在标记拒绝覆盖）。新增 T55–T60
   证明，含旧顺序对照 T58（证明 A4 顺序确实会留错标记）。
5. A4 的 39 项测试全部保留（T01–T39，T13 仍在 main() 里核对输出
   脱敏）；新增 T40–T60 共 21 项，总计 60 项。

证据边界（GT 第四轮复审第五节与第二轮独立技术审查第二节，本修订必须说清）：
本模拟建模的是 MockScriptRun，而不是实际修改后的 run_s23_once.py。
60/60 证明的是模拟客户端逻辑与入口门禁逻辑，不能升级为真实脚本
安全验收通过。真实脚本的入口参数、异常处理、审批文件读取链路、
argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均
尚未实际验证（见报告第二节第 4 项与第八节对照表）。两进程模拟
（T50–T54）建模的是“只传 JSON 文件字符串”的进程隔离，不是真实的
操作系统进程；D 标记写入时机模拟（T55–T60）建模的是清理步骤的成
功/失败顺序，不是真实的磁盘写入与进程退出语义。直接调用的门禁测试
（T23/T31/T33c）中样本绑定核对仅在提供恢复证据时执行；两进程完整
测试 T50 对样本绑定做端到端证明；真实脚本里样本绑定是强制的，证据
文件缺失即拒绝（见修正方案第六节）。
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

运行：python3 -B s23_stageA5_simulation.py
退出码：全部通过为 0，任一失败为 1（失败即停止）。
"""

import hashlib
import io
import json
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
# ---------------------------------------------------------------- A5 P0/P1 常量
# E 审批凭证（A5 P0 设计，见最小修正方案第七节）：A4 只查 JSON 字段，
# 改 JSON 就能冒充双批准。A5 改为双人独立签名审批：凭证字段仍为
# stage / instance / d_marker / approvers（仅作可读标签，不作证据）/
# approved_at / expires_at / approval_id，另加 signatures（凯哥、GT
# 各自的 Ed25519 签名）；E 入口只用基线公钥验证签名。--wal-restore
# 参数本身不是审批。
E_INSTANCE = "DB18-S23-ISOLATION-20261201"
E_D_MARKER_VALUE = "SAMPLE-MARKER-20261201"  # 隔离样本 marker（模拟占位）
# 审批有效窗口（模拟设定）：批准时刻 22:00 CST，有效至 23:00 CST；
# 窗口外（过期或未生效）一律拒绝。真实窗口由批准文本定。
E_APPROVED_AT = datetime(2026, 12, 1, 22, 0, tzinfo=CST)
E_EXPIRES_AT = datetime(2026, 12, 1, 23, 0, tzinfo=CST)
E_NOW_IN_WINDOW = datetime(2026, 12, 1, 22, 30, tzinfo=CST)
E_NOW_EXPIRED = datetime(2026, 12, 1, 23, 30, tzinfo=CST)
E_APPROVAL_ID = "E-APPROVAL-20261201-001"
# ---------------------------------------------------------------- A5 P0-2 常量
# 运行实例标识 run_id（GT 第二轮 P0-2）：一次 D/E 配对的唯一标识，
# 由 D 运行生成一次，写进 D 通过标记文件，并绑进 E 审批签名载荷；
# E 只从文件加载，永不自己生成。样本 marker 与 run_id 是两个不同的
# 标识：marker 是隔离样本行的键（快照 L151、L157-159、L187），run_id
# 是本次 D/E 配对的标识；两者都要跨进程传递、都要三方绑定。
E_RUN_ID = "S23-RUN-20261201-001"
# 正式库基线摘要（A4 加固方向②落地）：D 通过标记文件内追加本次运行
# 的正式库基线摘要；复制到其他运行或实例的标记因基线摘要不符而失效。
# 取值用快照原文的占位常量 expected_main（run_s23_once.py L21），
# 是已脱敏的占位串，不是真实库摘要；真实摘要由 source_state() 算出。
FORMAL_BASELINE_SHA256 = "REDACTED_PRODUCTION_SHA256"


def _fresh_sample_marker(process_tag):
    """建模快照 L151 的 marker="S23-"+uuid.uuid4().hex：每次运行生成
    新随机标记。模拟内用确定性派生代替真随机（保证重跑输出逐行一致）：
    同一进程标签每次得同一值，不同标签得不同值——建模“每次运行新
    marker”，不建模随机性本身。D 进程用标签 "D"；E 进程若错误地自己
    生成（旧行为），用标签 "E"，得不同值，验证必然失败（T51）。"""
    return "S23-" + hashlib.sha256(
        ("s23-a5-sample-marker-" + process_tag).encode("utf-8")
    ).hexdigest()[:32]


def _sample_rows_for(marker):
    """建模快照 L157-159 写入测试库的隔离样本行（company_id 与 log_id
    均取 marker）及 L187 从恢复库重读的样本行：两行内容由 marker 唯一
    确定；恢复库里查不到该 marker 的行，即样本绑定失败（T53）。"""
    return ["S23-TEST-company:" + marker,
            "S23-ISOLATION-TEST-log:" + marker]


# ---------------------------------------------------------------- Ed25519 参考实现（A5 P0，仅标准库）
# 选用理由（详见修订版技术调查报告第三节）：
# - Ed25519 是非对称签名：验证只需公钥，私钥永不上测试机。攻击者即使
#   能改审批 JSON，也拿不到批准人的私钥，无法伪造签名；这正是 GT 第四
#   轮 P0 要求的“改 JSON 不能冒充双批准”。
# - HMAC-SHA256 虽然标准库原生，但它是对称的：验证方必须持有密钥，
#   谁能读到验证密钥就能签名，防伪造的边界就只剩密钥库的访问控制，
#   且一旦执行账号能读到密钥，边界即坍塌。HMAC 只作备选，并须在报告
#   中写明其局限；本模拟建模 Ed25519。
# - 以下实现是 RFC 8032 参考实现（纯 Python，仅 hashlib + 大整数
#   运算），用于在模拟内真实验证签名（不是“返回 True 的假验证”）：
#   已用 RFC 8032 测试向量 1（空消息）核对——公钥、签名、验证全对，
#   篡改消息/签名/错公钥一律验证失败。注意：本实现只用于建模门禁逻辑，
#   不是生产密码学认证；真实脚本落地必须用受检库（如 cryptography
#   的 Ed25519），禁止把本参考实现当作生产密码学用。
# - 性能说明：纯 Python 大整数运算较慢，单次验证约 0.4 秒；E 入口每
#   次运行只验证两次签名，耗时可接受；密钥生成与签名只在测试准备时
#   做一次，不影响门禁逻辑。
_ED25519_b = 256
_ED25519_q = 2**255 - 19
_ED25519_l = 2**252 + 27742317777372353535851937790883648493
_ED25519_d = (-121665 * pow(121666, _ED25519_q - 2, _ED25519_q)
              % _ED25519_q)
_ED25519_I = pow(2, (_ED25519_q - 1) // 4, _ED25519_q)


def _ed25519_sha512(bts):
    return hashlib.sha512(bts).digest()


def _ed25519_inv(x):
    return pow(x, _ED25519_q - 2, _ED25519_q)


def _ed25519_xrecover(y):
    xx = (y * y - 1) * _ed25519_inv(_ED25519_d * y * y + 1) % _ED25519_q
    x = pow(xx, (_ED25519_q + 3) // 8, _ED25519_q)
    if (x * x - xx) % _ED25519_q != 0:
        x = x * _ED25519_I % _ED25519_q
    if (x * x - xx) % _ED25519_q != 0:
        raise ValueError("no square root")
    if x % 2 != 0:
        x = _ED25519_q - x
    return x


_ED25519_By = 4 * _ed25519_inv(5) % _ED25519_q
_ED25519_Bx = _ed25519_xrecover(_ED25519_By)
_ED25519_B = [_ED25519_Bx % _ED25519_q, _ED25519_By % _ED25519_q]


def _ed25519_edwards(P, Q):
    # 扭曲 Edwards 加法（曲线 -x^2 + y^2 = 1 + d x^2 y^2，a = -1）：
    # y3 = (y1*y2 + x1*x2) / (1 - d*x1*x2*y1*y2)。此处用加号；
    # 减号是常见误记，实测会把 2B 算出曲线外且 l*B 不等于单位元。
    x1, y1 = P
    x2, y2 = Q
    q = _ED25519_q
    d = _ED25519_d
    x3 = (x1 * y2 + x2 * y1) * _ed25519_inv(1 + d * x1 * x2 * y1 * y2 % q) % q
    y3 = (y1 * y2 + x1 * x2) * _ed25519_inv(1 - d * x1 * x2 * y1 * y2 % q) % q
    return [x3, y3]


def _ed25519_scalarmult(P, e):
    if e == 0:
        return [0, 1]
    Q = _ed25519_scalarmult(P, e // 2)
    Q = _ed25519_edwards(Q, Q)
    if e & 1:
        Q = _ed25519_edwards(Q, P)
    return Q


def _ed25519_encodeint(y):
    return y.to_bytes(32, "little")


def _ed25519_encodepoint(P):
    x, y = P
    bits = (y & ((1 << 255) - 1)) | ((x & 1) << 255)
    return bits.to_bytes(32, "little")


def _ed25519_bit(h, i):
    return (h[i // 8] >> (i % 8)) & 1


def _ed25519_decodeint(s):
    return int.from_bytes(s, "little")


def _ed25519_decodepoint(s):
    y = _ed25519_decodeint(s) & ((1 << 255) - 1)
    sign = _ed25519_bit(s, 255)
    x = _ed25519_xrecover(y)
    if x & 1 != sign:
        x = _ED25519_q - x
    return [x, y]


def _ed25519_hint(m):
    h = _ed25519_sha512(m)
    return int.from_bytes(h, "little")


def _ed25519_clamp(h):
    return 2**254 + sum(2**i * _ed25519_bit(h, i) for i in range(3, 254))


def _ed25519_publickey(sk):
    h = _ed25519_sha512(sk)
    a = _ed25519_clamp(h)
    A = _ed25519_scalarmult(_ED25519_B, a)
    return _ed25519_encodepoint(A)


def _ed25519_signature(m, sk, pk):
    h = _ed25519_sha512(sk)
    a = _ed25519_clamp(h)
    r = _ed25519_hint(h[32:] + m)
    R = _ed25519_scalarmult(_ED25519_B, r)
    S = (r + _ed25519_hint(_ed25519_encodepoint(R) + pk + m) * a) % _ED25519_l
    return _ed25519_encodepoint(R) + _ed25519_encodeint(S)


def _ed25519_checkvalid(sig, m, pk):
    """真实验证（不是假验证）：长度、曲线点、S 范围、等式逐项核对，
    任一不满足返回 False，不抛错（调用方统一按拒绝处理）。"""
    if len(sig) != 64 or len(pk) != 32:
        return False
    try:
        R = _ed25519_decodepoint(sig[:32])
        A = _ed25519_decodepoint(pk)
    except ValueError:
        return False
    S = _ed25519_decodeint(sig[32:])
    if S >= _ED25519_l:
        return False
    h = _ed25519_hint(_ed25519_encodepoint(R) + pk + m)
    return _ed25519_scalarmult(_ED25519_B, S) == _ed25519_edwards(
        R, _ed25519_scalarmult(A, h))


# ---------------------------------------------------------------- 审批信任模型（A5 P0）
class ExpectedContext:
    """期望上下文：本次运行的实例、D 标记期望值、运行实例标识与正式库
    基线摘要。由 main() 从批准的测试配置组装后显式传入 run_stage_e()；
    函数内部一律用它，不再读模块级常量（A5 P1 修正，GT 第四轮）。
    A5 P0-2 增加 run_id 与 baseline_sha256：E 进程的期望上下文由
    D 通过标记文件组装（见 run_e_process），不是由模块常量拼出来，
    否则两进程的 marker 永远对不上。"""

    def __init__(self, instance, marker, run_id=E_RUN_ID,
                 baseline_sha256=FORMAL_BASELINE_SHA256):
        self.instance = instance
        self.marker = marker
        self.run_id = run_id
        self.baseline_sha256 = baseline_sha256

    def __repr__(self):
        return ("ExpectedContext(instance=%r, marker=%r, run_id=%r, "
                "baseline_sha256=%r)" % (self.instance, self.marker,
                                         self.run_id,
                                         self.baseline_sha256))


class ApprovalTrust:
    """E 审批验证所需的信任材料（建模 E 入口读取的基线文件）：
    - public_keys：审批公钥基线（00-审批与基线/S23-审批公钥.json），
      只读，SHA-256 已登记；公钥绝不从审批凭证文件本身取，否则攻击者
      换一对自己的密钥就能自签自验。
    - revoked_ids：撤销清单（S23-E审批撤销.json），撤销后即拒绝。
    - consumed_ids：已用审批记录（S23-E审批已用.json），单次使用，
      用过即拒绝（防重复使用）。
    - watermark：时间水位（S23-时间水位.json），now 早于水位即拒绝
      （防时钟回拨；水位由每次成功验证后更新，只进不退）。"""

    def __init__(self, public_keys, revoked_ids=None, consumed_ids=None,
                 watermark=None):
        self.public_keys = dict(public_keys)
        self.revoked_ids = set(revoked_ids or ())
        self.consumed_ids = set(consumed_ids or ())
        self.watermark = watermark


def _approval_canonical(stage, instance, d_marker, approval_id,
                        approved_at, expires_at, approver,
                        run_id=E_RUN_ID):
    """待签名的规范载荷：固定键序 + 紧凑分隔 + UTF-8，签名绑定 stage /
    instance / d_marker / run_id / approval_id / approved_at /
    expires_at / approver 八项。approver 字段把签名绑定到签名人本人，
    防止把凯哥的签名挪到 GT 的槽位（交叉挪用）；run_id（A5 P0-2）把
    批准绑定到本次 D/E 配对，同一份批准不能挪到另一轮运行上用。"""
    payload = {"stage": stage, "instance": instance,
               "d_marker": d_marker, "run_id": run_id,
               "approval_id": approval_id,
               "approved_at": approved_at, "expires_at": expires_at,
               "approver": approver}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


# 测试专用密钥（仅模拟内建模批准机制用，绝不是真实批准人密钥）：
# 真实批准人的私钥由凯哥、GT 各自离线生成、各自保管，永不进项目、
# 永不上测试机、永不由待执行脚本生成，模拟里也不出现。此处两把测试
# 密钥由固定种子派生（可复现），只为让模拟能真实签名、真实验证；
# 报告与修正方案已写明真实密钥管理流程（见报告第三节）。
_KAI_TEST_SK = hashlib.sha256(b"s23-a5-test-signing-key-kai").digest()
_GT_TEST_SK = hashlib.sha256(b"s23-a5-test-signing-key-gt").digest()
_KAI_TEST_PK = _ed25519_publickey(_KAI_TEST_SK)
_GT_TEST_PK = _ed25519_publickey(_GT_TEST_SK)
TEST_PUBLIC_KEYS = {"凯哥": _KAI_TEST_PK, "GT": _GT_TEST_PK}
DEFAULT_EXPECTED = ExpectedContext(E_INSTANCE, E_D_MARKER_VALUE)


def _iso(value):
    """时间字段归一化：datetime 转 ISO 字符串（含 +08:00），字符串原样
    通过（供时区不一致等异常用例直接传字符串用例）。"""
    if isinstance(value, str):
        return value
    return value.isoformat()


def make_signed_e_approval(instance=E_INSTANCE,
                           d_marker=E_D_MARKER_VALUE,
                           approvers=("凯哥", "GT"),
                           approved_at=E_APPROVED_AT,
                           expires_at=E_EXPIRES_AT, stage="E",
                           approval_id=E_APPROVAL_ID,
                           signers=("凯哥", "GT"), run_id=E_RUN_ID):
    """带双人签名的 E 审批凭证（A5 P0 设计，见最小修正方案第七节）。
    signers 控制实际签名方：默认双人；只列一位时只生成该位签名
    （用于缺签名测试）。approvers 字段仅作可读标签，验证时不作证据
    （T40 证明：字段写双人、没有签名照样拒绝）。
    凭证文件置于 00-审批与基线/S23-E审批.json（方案设计，A 阶段不落地）。
    签名由批准人在测试机之外离线生成，模拟内由测试密钥代签以建模
    该流程；待执行脚本本身永不签名。"""
    approved_s = _iso(approved_at)
    expires_s = _iso(expires_at)
    approval = {"stage": stage, "instance": instance,
                "d_marker": d_marker, "run_id": run_id,
                "approvers": list(approvers),
                "approved_at": approved_s, "expires_at": expires_s,
                "approval_id": approval_id, "signatures": {}}
    for who in signers:
        sk = _KAI_TEST_SK if who == "凯哥" else _GT_TEST_SK
        pk = _ed25519_publickey(sk)
        canonical = _approval_canonical(stage, instance, d_marker,
                                        approval_id, approved_s, expires_s,
                                        who, run_id)
        approval["signatures"][who] = _ed25519_signature(
            canonical, sk, pk).hex()
    return approval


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
                       stage="D", result="pass", date="2026-12-01",
                       run_id=E_RUN_ID,
                       baseline_sha256=FORMAL_BASELINE_SHA256):
    """D 通过标记对象（A3 方案设计：00-审批与基线/S23认证通过.json，
    由 --auth-only 成功运行写入）。字段与修正方案第七节一致。
    A5 P0-2 增加 run_id（本次 D/E 配对的运行实例标识）与
    baseline_sha256（本次运行的正式库基线摘要，A4 加固方向②落地）：
    复制到其他运行或实例的标记因 run_id 或基线摘要不符而失效。"""
    return {"stage": stage, "result": result, "marker": marker,
            "instance": instance, "date": date, "run_id": run_id,
            "baseline_sha256": baseline_sha256}


def _verify_e_approval_signature(approval, now, trust):
    """签名先行核对（不依赖任何期望值）：结构、stage、approval_id、
    时间（解析、时区 +08:00、approved_at < expires_at、窗口内、水位）、
    未撤销、未用过、instance == 项目实例常量、两份 Ed25519 签名真实
    验证。任一不符即拒绝。顺序保证：签名先验证，绑定后核对——期望
    上下文由已验证签名的审批组装（见 run_e_process），绑定核对才有
    意义；若先拿审批组装期望值再验签名，绑定核对就是拿审批跟自己比，
    是空的。verify_e_approval() 首行调本函数。"""
    if not isinstance(approval, dict):
        raise StageRefused("E 审批凭证缺失：无 E 审批，拒绝执行 "
                           "WAL/备份/恢复（失败即停止）")
    if approval.get("stage") != "E":
        raise StageRefused("E 审批凭证 stage 不是 E：%r（失败即停止）"
                           % (approval.get("stage"),))
    approval_id = approval.get("approval_id")
    if not approval_id:
        raise StageRefused("E 审批凭证缺少 approval_id（失败即停止）")
    try:
        approved_at = datetime.fromisoformat(approval.get("approved_at"))
        expires_at = datetime.fromisoformat(approval.get("expires_at"))
    except Exception:  # noqa: BLE001
        raise StageRefused("E 审批凭证批准时间无法解析（失败即停止）")
    for label, moment in (("approved_at", approved_at),
                          ("expires_at", expires_at)):
        if moment.tzinfo is None:
            raise StageRefused("E 审批凭证 %s 缺少时区（失败即停止）"
                               % label)
        if moment.utcoffset() != timedelta(hours=8):
            raise StageRefused("E 审批凭证 %s 时区不是 CST（+08:00）"
                               "（失败即停止）" % label)
    if approved_at >= expires_at:
        raise StageRefused("E 审批凭证批准时间无效：approved_at 不早于 "
                           "expires_at（失败即停止）")
    if now < approved_at or now >= expires_at:
        raise StageRefused("E 审批凭证不在有效窗口内（过期或未生效，"
                           "失败即停止）")
    if trust.watermark is not None and now < trust.watermark:
        raise StageRefused("当前时间早于时间水位：疑似时钟回拨，拒绝"
                           "执行（失败即停止）")
    if approval_id in trust.revoked_ids:
        raise StageRefused("E 审批凭证已被撤销：%s（失败即停止）"
                           % approval_id)
    if approval_id in trust.consumed_ids:
        raise StageRefused("E 审批凭证已被使用过：%s 不可重复使用"
                           "（失败即停止）" % approval_id)
    if approval.get("instance") != E_INSTANCE:
        raise StageRefused("E 审批凭证绑定的实例与本次项目实例不一致"
                           "（失败即停止）")
    signatures = approval.get("signatures")
    if not isinstance(signatures, dict):
        raise StageRefused("E 审批凭证缺少签名证据：改 JSON 字段不能"
                           "冒充批准（失败即停止）")
    for approver in ("凯哥", "GT"):
        sig_hex = signatures.get(approver)
        if not sig_hex:
            raise StageRefused("E 审批凭证缺少%s的签名（失败即停止）"
                               % approver)
        pk = trust.public_keys.get(approver)
        if pk is None:
            raise StageRefused("审批公钥基线缺少%s的公钥（失败即停止）"
                               % approver)
        try:
            sig = bytes.fromhex(sig_hex)
        except Exception:  # noqa: BLE001
            raise StageRefused("E 审批凭证%s的签名不是合法 hex"
                               "（失败即停止）" % approver)
        canonical = _approval_canonical(
            approval.get("stage"), approval.get("instance"),
            approval.get("d_marker"), approval_id,
            approval.get("approved_at"), approval.get("expires_at"),
            approver, approval.get("run_id"))
        if not _ed25519_checkvalid(sig, canonical, pk):
            raise StageRefused("E 审批凭证%s的签名验证失败：内容可能"
                               "被篡改（失败即停止）" % approver)
    return True


def verify_e_approval(approval, expected, now, trust):
    """A5 P0：E 独立审批凭证验证——验证签名，不再验证“字段写了谁”。
    A4 只查 approvers / approval_id 等 JSON 字段，改 JSON 就能冒充双
    批准（GT 第四轮 P0）。本修订分两步，顺序固定：
    1. 签名先行（_verify_e_approval_signature）：不依赖任何期望值，
    先验证两份签名及其内容完整性、时间、撤销、已用、实例常量；
    2. 绑定核对：instance / d_marker / run_id 与 expected 绑定一致。
    注意：approvers 字段仅作可读标签，验证时不作证据（字段写双人、
    没有签名照样拒绝，T40）；公钥只从基线取，绝不从凭证文件本身取
    （否则攻击者换一对自己的密钥就能自签自验）；--wal-restore 参数
    本身不是审批。"""
    _verify_e_approval_signature(approval, now, trust)
    if approval.get("instance") != expected.instance:
        raise StageRefused("E 审批凭证绑定的实例与本次项目实例不一致"
                           "（失败即停止）")
    if approval.get("d_marker") != expected.marker:
        raise StageRefused("E 审批凭证绑定的 D 通过标记与本次运行不一致"
                           "（失败即停止）")
    if approval.get("run_id") != expected.run_id:
        raise StageRefused("E 审批凭证绑定的运行实例与本次运行不一致"
                           "（失败即停止）")
    return True


def verify_d_marker(d_marker, expected):
    """A4 P1-1 + A5 P0-2：D 通过标记逐项核对——stage / result / marker /
    instance / run_id / baseline_sha256，任一不符即拒绝（A3 代码只查
    了 marker，A4 扩到四项，A5 再加 run_id 与基线摘要两项）。
    expected 是 ExpectedContext（A5 P1：显式传入，不读模块常量）。
    返回 True 表示六项全过。"""
    if not isinstance(d_marker, dict):
        raise StageRefused("D 通过标记无效：不是标记对象（失败即停止）")
    if d_marker.get("stage") != "D":
        raise StageRefused("D 通过标记 stage 不是 D：%r（失败即停止）"
                           % (d_marker.get("stage"),))
    if d_marker.get("result") != "pass":
        raise StageRefused("D 通过标记 result 不是 pass：%r（失败即停止）"
                           % (d_marker.get("result"),))
    if d_marker.get("marker") != expected.marker:
        raise StageRefused("D 通过标记 marker 与本次运行不一致"
                           "（失败即停止）")
    if d_marker.get("instance") != expected.instance:
        raise StageRefused("D 通过标记 instance 与本次项目实例不一致"
                           "（失败即停止）")
    if d_marker.get("run_id") != expected.run_id:
        raise StageRefused("D 通过标记 run_id 与本次运行实例不一致"
                           "（失败即停止）")
    if d_marker.get("baseline_sha256") != expected.baseline_sha256:
        raise StageRefused("D 通过标记基线摘要与本次正式库基线不一致"
                           "（失败即停止）")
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
    E 双人签名审批凭证（A5 P0）双重门禁；
    无 flag：拒绝运行，不设默认全链条。
    E 段的 5 个操作（快照 L166-194：stop 后的 WAL TRUNCATE、复制备份、
    复制恢复库、integrity_check、再次启动）只以计数器建模，
    模拟内永不执行真实操作。
    A4 改（GT P1-2）：mode 不再是类内隐式状态供 run_stage_e() 自由
    读取——run_stage_e(mode, d_marker, e_approval, now) 要求 mode
    作显式参数传递，与修正方案的 run_stage_e(mode, d, db, marker,
    expected, e_approval) 签名一致。
    A5 改（GT P1）：run_stage_e() 增加显式 expected 参数，内部核对
    一律用收到的 expected（ExpectedContext），不再读模块级常量
    E_INSTANCE / E_D_MARKER_VALUE；main_entry 显式把 self.expected
    传下去。信任材料（公钥基线、撤销清单、已用记录、时间水位）由
    ApprovalTrust 持有，建模 E 入口读取的基线文件。
    A5 改（GT 第二轮 P0-2）：D 进程的样本 marker 只生成一次，随 D 通
    过标记文件传给 E 进程；E 进程只从文件加载，永不为验证生成自己的
    marker（否则两进程 marker 必然不同，验证必然失败）。E 入口另做
    样本绑定：用 D 的 marker 重读恢复库样本行，与 D 证据比对。
    A5 改（GT 第二轮 P0-3）：run_auth_only() 在全部清理与对账成功
    之后才写 D 通过标记（标记写在 try/finally 块之后；finally 抛错则
    标记写不到）。失败注入参数（fail_stop / fail_config_restore /
    fail_baseline / fail_marker_write）只用于 T55–T60 建模 finally
    各步骤失败，正常路径全为 False。"""

    def __init__(self, transport, logger, mode, d_marker=None,
                 e_approval=None, now=None, expected=None, trust=None,
                 fail_stop=False, fail_config_restore=False,
                 fail_baseline=False, fail_marker_write=False,
                 restored_sample=None, expected_sample=None):
        self._t = transport
        self._log = logger
        self.mode = mode  # "auth-only" / "wal-restore" / None
        self.d_marker = d_marker
        self.e_approval = e_approval
        self.now = now if now is not None else E_NOW_IN_WINDOW
        # A5 P1：期望上下文由调用方显式给，不从模块常量偷取。
        self.expected = expected if expected is not None else DEFAULT_EXPECTED
        # A5 P0：信任材料（公钥基线 / 撤销 / 已用 / 水位），建模基线文件。
        self.trust = trust if trust is not None else ApprovalTrust(
            TEST_PUBLIC_KEYS)
        # A5 P0-3：失败注入（仅测试用，建模 finally 各步骤失败）。
        self.fail_stop = fail_stop
        self.fail_config_restore = fail_config_restore
        self.fail_baseline = fail_baseline
        self.fail_marker_write = fail_marker_write
        # A5 P0-2：恢复库样本（建模 04-备份与恢复/S23恢复验证.db）与
        # D 证据里的期望样本行（建模 05-完整性验证/S23恢复结果.json）。
        # 均为 None 时样本绑定核对跳过（直接调用的门禁测试）；两进程
        # 完整测试（T50）必提供，真实脚本里样本绑定是强制的。
        self.restored_sample = restored_sample
        self.expected_sample = expected_sample
        # A5 P0-3：磁盘上的 D 通过标记文件内容；None 表示未写入。
        self.d_pass_marker = None
        self.instance_stopped = False
        self.config_restored = False
        self.counters = {op: 0 for op in E_OPERATIONS}
        self.e_entry_invocations = 0
        self.baseline_checked = False

    def _e_op(self, name):
        # 仅计数，不执行任何真实操作（模拟内 E 操作永不执行）。
        self.counters[name] += 1

    def _stop_instance(self):
        """建模 finally 第一步：停实例（快照 stop(pair)）。失败注入
        时抛错，模拟服务停止失败。"""
        if self.fail_stop:
            raise StageRefused("服务停止失败：实例未能停止（失败即停止）")
        self.instance_stopped = True

    def _restore_config(self):
        """建模 finally 第二步：恢复配置（快照 config.write_bytes(
        original)）。失败注入时抛错，模拟配置恢复失败。"""
        if self.fail_config_restore:
            raise StageRefused("配置恢复失败：auth_config.json 未能恢复"
                               "（失败即停止）")
        self.config_restored = True

    def check_formal_baseline(self):
        """建模 finally 块的正式库基线核对（两种模式共有，见快照
        L195-202：恢复配置、核对正式库前后一致）。失败注入时抛错，
        模拟正式库前后对账失败（source != end 的 assert 失败）。"""
        if self.fail_baseline:
            raise StageRefused("正式库前后对账失败：正式库或边车文件"
                               "已变化（失败即停止）")
        self.baseline_checked = True

    def _cleanup_after_auth(self):
        """建模 finally 块的三步清理（顺序与快照 L195-202 一致）：
        停实例 → 恢复配置 → 正式库基线核对。任一步失败即抛错，调用方
        的 D 通过标记写不到（A5 P0-3 的核心顺序保证）。"""
        self._stop_instance()
        self._restore_config()
        self.check_formal_baseline()

    def _write_d_pass_marker(self, marker):
        """建模 D 通过标记写入（A5 P0-3 修正后的顺序才调用本函数）：
        全部清理与对账成功之后才写；已存在标记拒绝覆盖（防旧标记被悄
        悄替换）；写失败（注入）不留有效标记。真实脚本里本步用临时文件
        + 原子改名（os.replace），写一半崩溃也不留有效标记；模拟内以
        “失败即不赋值”建模同一保证。"""
        if self.d_pass_marker is not None:
            raise StageRefused("D 通过标记已存在，拒绝覆盖（失败即停止）")
        if self.fail_marker_write:
            raise StageRefused("D 通过标记写入失败：磁盘上无有效标记"
                               "（失败即停止）")
        self.d_pass_marker = make_d_pass_marker(
            marker=marker, instance=self.expected.instance,
            run_id=self.expected.run_id,
            baseline_sha256=self.expected.baseline_sha256)

    def _verify_sample_binding(self, marker):
        """A5 P0-2 样本绑定：用 D 的 marker 重读恢复库样本行，与 D 证据
        里的期望样本行比对（建模快照 L187 sample_rows(v, marker) 与
        L190 actual==expected）。恢复库里查不到该 marker 的行，或行内
        容与 D 证据不符，即拒绝——防止恢复库被换、样本被掉包。
        restored_sample / expected_sample 均为 None 时跳过（直接调用
        的门禁测试不建模磁盘）；两进程完整测试必提供。"""
        if self.restored_sample is None or self.expected_sample is None:
            return True
        actual = self.restored_sample.get(marker)
        if actual is None:
            raise StageRefused("样本绑定失败：恢复库里没有该 marker 的"
                               "样本行（失败即停止）")
        if actual != self.expected_sample:
            raise StageRefused("样本绑定失败：恢复库样本行与 D 证据不符"
                               "（失败即停止）")
        return True

    def run_auth_only(self, client):
        """建模 --auth-only：登录 + overview，校验通过后即 return，
        代码结构上绝不进入 E 段（本函数内无任何 E 调用点）。
        A5 P0-3 修正顺序（对照 A4 修正方案 L330-334 的旧顺序：try 内先
        写标记再 return，finally 后对账——对账失败会留错标记）：
        本函数先在 try 里做认证，finally 块做三步清理（停实例、恢复
        配置、正式库基线核对），全部成功之后才在 try/finally 块之外
        写 D 通过标记；finally 任一步抛错，标记写不到。样本 marker
        由本次 D 运行一次生成（建模快照 L151 uuid），随标记文件传给 E。
        返回值仍为 {"auth": "pass"}（T20/T32 契约不变）；标记内容见
        self.d_pass_marker。"""
        if self.mode != "auth-only":
            raise StageRefused("--auth-only 入口要求 mode=auth-only，"
                               "当前 mode=%r" % (self.mode,))
        marker = _fresh_sample_marker("D")
        try:
            client.login()
            client.get_overview()
            client.clear()
        finally:
            self._cleanup_after_auth()
        self._write_d_pass_marker(marker)
        self._log.info("S23 AUTH PASS：认证验证通过，清理与对账全部成功"
                       "后写入 D 通过标记；WAL/备份/恢复未执行（模拟）")
        return {"auth": "pass"}

    def run_auth_only_old_order(self, client):
        """复现 A4 修正方案 L330-334 的旧顺序：try 内先写 D 通过标记
        再 return 0，finally 后做清理与对账。仅用于 T58 对照证明，不在
        任何正常路径调用。finally 对账失败时，标记已在磁盘上——这正是
        GT 第二轮 P0-3 指出的缺陷。"""
        if self.mode != "auth-only":
            raise StageRefused("--auth-only 入口要求 mode=auth-only，"
                               "当前 mode=%r" % (self.mode,))
        marker = _fresh_sample_marker("D")
        try:
            client.login()
            client.get_overview()
            client.clear()
            self._write_d_pass_marker(marker)  # 旧顺序：先写标记
        finally:
            self._cleanup_after_auth()
        return {"auth": "pass"}

    def run_stage_e(self, mode, d_marker, e_approval, expected, now):
        """建模 --wal-restore 独立入口的门禁（只建模门，不执行操作）。
        A4 改（GT P1-2）：mode 作显式参数，不读任何隐式全局变量。
        A5 改（GT P1）：expected 作显式参数，内部核对一律用收到的
        expected，不再读模块级 E_INSTANCE / E_D_MARKER_VALUE。
        纵深防御：函数首行依次自检——模式、D 通过标记六项逐项核对
        （A4 P1-1 四项 + A5 P0-2 run_id 与基线摘要两项）、E 双人签名
        审批凭证（A5 P0：两份签名分别用基线公钥真实验证）、样本绑定
        （A5 P0-2：用 D 的 marker 重读恢复库样本行，与 D 证据比对），
        任一不满足即拒绝。--wal-restore 参数本身不是审批：无 E 审批
        凭证即拒绝。门全开时先把本凭证记为已用（单次使用，防重复使用），
        再更新时间水位（防时钟回拨），然后只记录“入口已到达”，不执行
        任何 E 操作——真实执行须单独批准，A 阶段模拟永不执行 WAL/
        备份/恢复。"""
        self.e_entry_invocations += 1
        if mode != "wal-restore":
            raise StageRefused("E 入口要求 --wal-restore，当前 mode=%r"
                               % (mode,))
        verify_d_marker(d_marker, expected)
        verify_e_approval(e_approval, expected, now, self.trust)
        self._verify_sample_binding(expected.marker)
        self.trust.consumed_ids.add(e_approval.get("approval_id"))
        if self.trust.watermark is None or now > self.trust.watermark:
            self.trust.watermark = now
        self._log.info("E 入口已到达（模拟）：门禁全开，但不执行任何 E 操作")
        return "entered-but-not-executed"

    def main_entry(self, client):
        """建模修正后 main() 的入口分发：无 flag 即拒绝，
        不设默认全链条（原脚本无 flag 即跑完整链条，是 GT 新增 P0
        禁止的根源）。A4 改：mode 以显式参数传给 run_stage_e()，
        不依赖隐式全局变量。A5 改：expected 同样显式传给
        run_stage_e()，不依赖模块级常量。"""
        if self.mode == "auth-only":
            return self.run_auth_only(client)
        if self.mode == "wal-restore":
            return self.run_stage_e(self.mode, self.d_marker,
                                    self.e_approval, self.expected,
                                    self.now)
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


# ---------------------------------------------------------------- 两进程模拟（A5 P0-2）
def _expected_from_approval(approval):
    """E 进程的期望上下文由已验证签名的 E 审批组装（instance / marker /
    run_id 全取审批里的签发值；基线摘要取本次运行的正式库基线常量，
    真实脚本里由 E 运行时重算 source_state() 得出），不是由 D 标记
    文件拼出来——否则拿文件跟自己比，核对是空的：D 标记文件是被核对
    的对象，签过名的审批才是独立的锚。instance 在真实脚本里另与批准
    文本的项目实例常量 INSTANCE 比对（审批的 instance 本身已签名，
    此处取审批值即等价于取常量）。"""
    return ExpectedContext(approval["instance"], approval["d_marker"],
                           approval["run_id"], FORMAL_BASELINE_SHA256)


def run_d_process(logger):
    """模拟 D 进程（独立 MockScriptRun，--auth-only）：生成本次运行
    唯一的样本 marker，认证通过、清理与对账成功后写 D 通过标记文件；
    同时把恢复证据（期望样本行）与恢复库样本写进磁盘快照。
    磁盘快照只含 JSON 字符串——模拟两进程之间唯一的传递物：文件。
    返回 (run, disk)：run 仅供断言对象隔离性，E 进程绝不读它。"""
    transport = FakeTransport()
    client = LoopbackClient(transport, logger)
    run = MockScriptRun(transport, logger, mode="auth-only")
    result = run.main_entry(client)
    assert result == {"auth": "pass"}
    assert run.d_pass_marker is not None
    marker = run.d_pass_marker["marker"]
    disk = {
        "00-审批与基线/S23认证通过.json": json.dumps(
            run.d_pass_marker, ensure_ascii=False, sort_keys=True),
        "05-完整性验证/S23恢复结果.json": json.dumps(
            {"marker": marker,
             "expected_sample": _sample_rows_for(marker)},
            ensure_ascii=False, sort_keys=True),
        "04-备份与恢复/S23恢复验证.db样本.json": json.dumps(
            {marker: _sample_rows_for(marker)},
            ensure_ascii=False, sort_keys=True),
    }
    return run, disk


def run_e_process(logger, disk, e_approval, expected, now, trust=None):
    """模拟 E 进程（全新 MockScriptRun，--wal-restore）：只从磁盘快照
    读 D 标记与恢复证据，绝不生成自己的样本 marker；调 main_entry。
    磁盘快照先经 JSON 往返深拷贝——E 进程读到的对象与 D 进程写出的
    对象不是同一个 Python 对象（T50 断言这一点，证明两进程只靠文件
    传递，不共享内存）。返回 (run, result)。"""
    disk_copy = json.loads(json.dumps(disk))
    d_marker = json.loads(
        disk_copy["00-审批与基线/S23认证通过.json"])
    restore_evidence = json.loads(
        disk_copy["05-完整性验证/S23恢复结果.json"])
    restored_sample = json.loads(
        disk_copy["04-备份与恢复/S23恢复验证.db样本.json"])
    run = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                        d_marker=d_marker, e_approval=e_approval,
                        expected=expected, now=now, trust=trust,
                        restored_sample=restored_sample,
                        expected_sample=restore_evidence["expected_sample"])
    return run, run.main_entry(FakeTransport())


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
                          make_signed_e_approval(), DEFAULT_EXPECTED,
                          E_NOW_IN_WINDOW)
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
        run22.run_stage_e("wal-restore", None, None, DEFAULT_EXPECTED,
                          E_NOW_IN_WINDOW)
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
                          e_approval=make_signed_e_approval())
    try:
        entered = run23.run_stage_e("wal-restore", make_d_pass_marker(),
                                    make_signed_e_approval(),
                                    DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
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
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T27", False, "无 E 审批的 E 入口未被拒绝")
    except StageRefused:
        check("T27", all(v == 0 for v in run27.counters.values()),
              "有 D 标记、无 E 审批：拒绝；--wal-restore 参数本身不是审批；"
              "E 操作计数器全 0")

    # T28（A4 P0）：E 审批绑定错误实例 → 拒绝。A5 改：该凭证由双人
    # 真实签名（签名对其自身内容有效），但 instance 与 expected 不
    # 一致，绑定核对即拒绝——签名有效不等于绑定正确。
    run28 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(
                              instance="DB18-S23-ISOLATION-OTHER"))
    try:
        run28.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(
                              instance="DB18-S23-ISOLATION-OTHER"),
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T28", False, "错误实例的 E 审批未被拒绝")
    except StageRefused:
        check("T28", all(v == 0 for v in run28.counters.values()),
              "E 审批绑定错误实例：拒绝；E 操作计数器全 0")

    # T29（A4 P0）：E 审批绑定错误 D 标记 → 拒绝。A5 改：该凭证由双人
    # 真实签名（签名对其自身内容有效），但 d_marker 与 expected 不
    # 一致，绑定核对即拒绝。
    run29 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(
                              d_marker="SAMPLE-MARKER-OTHER"))
    try:
        run29.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(
                              d_marker="SAMPLE-MARKER-OTHER"),
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T29", False, "错误 D 标记的 E 审批未被拒绝")
    except StageRefused:
        check("T29", all(v == 0 for v in run29.counters.values()),
              "E 审批绑定错误 D 标记：拒绝；E 操作计数器全 0")

    # T30（A4 P0）：审批凭证失效（过期）→ 拒绝。
    run30 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(),
                          now=E_NOW_EXPIRED)
    try:
        run30.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(), DEFAULT_EXPECTED,
                          E_NOW_EXPIRED)
        check("T30", False, "过期 E 审批未被拒绝")
    except StageRefused:
        check("T30", all(v == 0 for v in run30.counters.values()),
              "审批凭证过期（23:30 已过 23:00 有效期）：拒绝；"
              "E 操作计数器全 0")

    # T31（A4 P0）：D 和 E 审批全部有效 → 仅证明可以通过门禁，
    # 仍不执行真实 E 操作（入口记录 1 次，计数器全 0）。
    run31 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval())
    try:
        entered31 = run31.run_stage_e("wal-restore", make_d_pass_marker(),
                                      make_signed_e_approval(),
                                      DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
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
                           make_signed_e_approval(), DEFAULT_EXPECTED,
                           E_NOW_IN_WINDOW)
        explicit_refused = False
    except StageRefused:
        explicit_refused = True
    run33c = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval())
    try:
        entered33 = run33c.run_stage_e("wal-restore", make_d_pass_marker(),
                                       make_signed_e_approval(),
                                       DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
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
            DEFAULT_EXPECTED)
        check("T34", False, "旧标记重复使用未被拒绝")
    except StageRefused:
        check("T34", True,
              "旧标记重复使用：marker 与本次运行不一致，拒绝")

    # T35（A4 P1-1）：D 标记绑定错误实例 → 拒绝。
    try:
        verify_d_marker(make_d_pass_marker(
            instance="DB18-S23-ISOLATION-OTHER"),
            DEFAULT_EXPECTED)
        check("T35", False, "错误实例的 D 标记未被拒绝")
    except StageRefused:
        check("T35", True, "D 标记 instance 与本次项目实例不一致，拒绝")

    # T36（A4 P1-1）：标记篡改 → 拒绝（result 被改为 fail；stage 被
    # 改为 X，两种子情形均拒绝）。
    tampered = 0
    try:
        verify_d_marker(make_d_pass_marker(result="fail"),
                        DEFAULT_EXPECTED)
    except StageRefused:
        tampered += 1
    try:
        verify_d_marker(make_d_pass_marker(stage="X"),
                        DEFAULT_EXPECTED)
    except StageRefused:
        tampered += 1
    check("T36", tampered == 2,
          "标记篡改：result=fail 与 stage=X 两种子情形均拒绝")

    # T37（A4 P1-1）：无效标记 → 拒绝（None；缺字段的空对象）。
    invalid = 0
    try:
        verify_d_marker(None, DEFAULT_EXPECTED)
    except StageRefused:
        invalid += 1
    try:
        verify_d_marker({}, DEFAULT_EXPECTED)
    except StageRefused:
        invalid += 1
    check("T37", invalid == 2,
          "无效标记：None 与缺字段空对象均拒绝")

    # T38（A4 P0）：E 审批批准人不全（只有凯哥，缺 GT）→ 拒绝。A5 改：
    # 该凭证的 approvers 字段只列凯哥，且只有凯哥一份签名——缺 GT 签名
    # 即拒绝；字段与签名一致，仍不通过（单人批准不够）。
    run38 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(
                              approvers=("凯哥",), signers=("凯哥",)))
    try:
        run38.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(
                              approvers=("凯哥",), signers=("凯哥",)),
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T38", False, "批准人不全的 E 审批未被拒绝")
    except StageRefused:
        check("T38", all(v == 0 for v in run38.counters.values()),
              "E 审批批准人不全（缺 GT）：拒绝；E 操作计数器全 0")

    # T39（A4 P0）：E 审批 stage 字段错误（stage=D）→ 拒绝。A5 改：
    # 该凭证由双人真实签名（签名对其 stage=D 的内容有效），但 stage
    # 不是 E，结构核对即拒绝。
    run39 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(stage="D"))
    try:
        run39.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(stage="D"),
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T39", False, "stage 错误的 E 审批未被拒绝")
    except StageRefused:
        check("T39", all(v == 0 for v in run39.counters.values()),
              "E 审批 stage 不是 E：拒绝；E 操作计数器全 0")

    # T40（A5 P0）：伪造 approvers 字段 → 拒绝。approvers 字段写双人、
    # 但没有签名（两种子情形：signatures 为空对象；signatures 键被
    # 删掉），字段写了谁不作证据，没有签名照样拒绝。
    forged = 0
    run40a = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval(signers=()))
    try:
        run40a.run_stage_e("wal-restore", make_d_pass_marker(),
                           make_signed_e_approval(signers=()),
                           DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        forged += 1
    approval40b = make_signed_e_approval()
    del approval40b["signatures"]
    run40b = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=approval40b)
    try:
        run40b.run_stage_e("wal-restore", make_d_pass_marker(),
                           approval40b, DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        forged += 1
    check("T40", forged == 2
          and all(v == 0 for v in run40a.counters.values())
          and all(v == 0 for v in run40b.counters.values()),
          "伪造 approvers 字段：字段写双人、无签名（空 signatures 与删"
          " signatures 键两种子情形）均拒绝；E 操作计数器全 0")

    # T41（A5 P0）：伪造 approval_id → 拒绝。签发后改 approval_id，
    # 签名载荷含 approval_id，改后签名验证即失败。
    approval41 = make_signed_e_approval()
    approval41["approval_id"] = "E-APPROVAL-20261201-999"
    run41 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=approval41)
    try:
        run41.run_stage_e("wal-restore", make_d_pass_marker(),
                          approval41, DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T41", False, "伪造 approval_id 未被拒绝")
    except StageRefused:
        check("T41", all(v == 0 for v in run41.counters.values()),
              "伪造 approval_id：签发后改 approval_id，签名验证失败，"
              "拒绝；E 操作计数器全 0")

    # T42（A5 P0）：修改签名内容 → 拒绝。两种子情形：(a) 翻转凯哥签名
    # 的一个字节；(b) 把 approved_at 改到窗口内另一时刻（22:15）且不
    # 重签——签名载荷含 approved_at，改后签名即失效。
    tampered_sig = 0
    approval42a = make_signed_e_approval()
    sig42 = approval42a["signatures"]["凯哥"]
    approval42a["signatures"]["凯哥"] = (
        "b" if sig42[0] != "b" else "a") + sig42[1:]
    run42a = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=approval42a)
    try:
        run42a.run_stage_e("wal-restore", make_d_pass_marker(),
                           approval42a, DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        tampered_sig += 1
    approval42b = make_signed_e_approval()
    approval42b["approved_at"] = "2026-12-01T22:15:00+08:00"
    run42b = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=approval42b)
    try:
        run42b.run_stage_e("wal-restore", make_d_pass_marker(),
                           approval42b, DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        tampered_sig += 1
    check("T42", tampered_sig == 2
          and all(v == 0 for v in run42a.counters.values())
          and all(v == 0 for v in run42b.counters.values()),
          "修改签名内容：翻转签名一字节、改 approved_at 不重签两种子"
          "情形均拒绝；E 操作计数器全 0")

    # T43（A5 P0）：只有凯哥签名 → 拒绝。approvers 字段写双人、签名只
    # 有凯哥一份（与 T38 的区别：T38 的字段与签名都只有凯哥；这里字段
    # 写双人、签名缺 GT，照样拒绝——字段不作证据）。
    run43 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(
                              signers=("凯哥",)))
    try:
        run43.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(signers=("凯哥",)),
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T43", False, "只有凯哥签名的 E 审批未被拒绝")
    except StageRefused:
        check("T43", all(v == 0 for v in run43.counters.values()),
              "只有凯哥签名（字段写双人）：缺 GT 签名，拒绝；"
              "E 操作计数器全 0")

    # T44（A5 P0）：只有 GT 签名 → 拒绝（与 T43 对称）。
    run44 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(
                              signers=("GT",)))
    try:
        run44.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(signers=("GT",)),
                          DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T44", False, "只有 GT 签名的 E 审批未被拒绝")
    except StageRefused:
        check("T44", all(v == 0 for v in run44.counters.values()),
              "只有 GT 签名（字段写双人）：缺凯哥签名，拒绝；"
              "E 操作计数器全 0")

    # T45（A5 P0）：两份签名均有效且绑定一致 → 仅通过门禁，不执行 E。
    # 含样本绑定：恢复库样本行与 D 证据一致。
    run45 = MockScriptRun(
        FakeTransport(), logger, mode="wal-restore",
        d_marker=make_d_pass_marker(),
        e_approval=make_signed_e_approval(),
        restored_sample={E_D_MARKER_VALUE: _sample_rows_for(
            E_D_MARKER_VALUE)},
        expected_sample=_sample_rows_for(E_D_MARKER_VALUE))
    try:
        entered45 = run45.run_stage_e(
            "wal-restore", make_d_pass_marker(), make_signed_e_approval(),
            DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        check("T45", entered45 == "entered-but-not-executed"
              and run45.e_entry_invocations == 1
              and all(v == 0 for v in run45.counters.values()),
              "两份签名均有效且绑定一致、样本绑定一致：仅通过门禁；"
              "E 操作计数器仍全 0，仍不执行真实 E 操作")
    except Exception as exc:  # noqa: BLE001
        check("T45", False, "失败：%r" % exc)

    # T46（A5 P0）：旧审批凭证重复使用 → 拒绝。同一份凭证、同一个
    # 信任材料（已用记录）：第一次通过门禁并记为已用，第二次即拒绝。
    trust46 = ApprovalTrust(TEST_PUBLIC_KEYS)
    approval46 = make_signed_e_approval()
    run46a = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=approval46, trust=trust46)
    try:
        entered46 = run46a.run_stage_e("wal-restore", make_d_pass_marker(),
                                       approval46, DEFAULT_EXPECTED,
                                       E_NOW_IN_WINDOW)
        first_ok = (entered46 == "entered-but-not-executed"
                    and E_APPROVAL_ID in trust46.consumed_ids)
    except Exception:  # noqa: BLE001
        first_ok = False
    run46b = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=approval46, trust=trust46)
    try:
        run46b.run_stage_e("wal-restore", make_d_pass_marker(),
                           approval46, DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
        second_refused = False
    except StageRefused:
        second_refused = True
    check("T46", first_ok and second_refused
          and all(v == 0 for v in run46a.counters.values())
          and all(v == 0 for v in run46b.counters.values()),
          "旧审批凭证重复使用：第一次通过并记为已用，第二次拒绝；"
          "E 操作计数器全 0")

    # T47（A5 P0）：审批撤销后 → 拒绝。approval_id 在撤销清单里。
    trust47 = ApprovalTrust(TEST_PUBLIC_KEYS,
                            revoked_ids={E_APPROVAL_ID})
    run47 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                          d_marker=make_d_pass_marker(),
                          e_approval=make_signed_e_approval(),
                          trust=trust47)
    try:
        run47.run_stage_e("wal-restore", make_d_pass_marker(),
                          make_signed_e_approval(), DEFAULT_EXPECTED,
                          E_NOW_IN_WINDOW)
        check("T47", False, "已撤销的 E 审批未被拒绝")
    except StageRefused:
        check("T47", all(v == 0 for v in run47.counters.values()),
              "审批撤销后：approval_id 在撤销清单里，拒绝；"
              "E 操作计数器全 0")

    # T48（A5 P0）：时间无效或时区不一致 → 拒绝。四种子情形均拒绝：
    # (a) approved_at 无时区（naive）；(b) approved_at 时区偏移非
    # +08:00（+09:00）；(c) approved_at 不早于 expires_at；
    # (d) now 早于时间水位（疑似时钟回拨）。
    bad_time = 0
    run48a = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval(
                               approved_at=datetime(2026, 12, 1, 22, 0)))
    try:
        run48a.run_stage_e("wal-restore", make_d_pass_marker(),
                           make_signed_e_approval(
                               approved_at=datetime(2026, 12, 1, 22, 0)),
                           DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        bad_time += 1
    run48b = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval(
                               approved_at=datetime(
                                   2026, 12, 1, 22, 0,
                                   tzinfo=timezone(timedelta(hours=9)))))
    try:
        run48b.run_stage_e("wal-restore", make_d_pass_marker(),
                           make_signed_e_approval(
                               approved_at=datetime(
                                   2026, 12, 1, 22, 0,
                                   tzinfo=timezone(timedelta(hours=9)))),
                           DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        bad_time += 1
    run48c = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval(
                               expires_at=datetime(2026, 12, 1, 22, 0,
                                                   tzinfo=CST)))
    try:
        run48c.run_stage_e("wal-restore", make_d_pass_marker(),
                           make_signed_e_approval(
                               expires_at=datetime(2026, 12, 1, 22, 0,
                                                   tzinfo=CST)),
                           DEFAULT_EXPECTED, E_NOW_IN_WINDOW)
    except StageRefused:
        bad_time += 1
    trust48d = ApprovalTrust(
        TEST_PUBLIC_KEYS,
        watermark=datetime(2026, 12, 1, 22, 45, tzinfo=CST))
    run48d = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval(),
                           trust=trust48d)
    try:
        run48d.run_stage_e("wal-restore", make_d_pass_marker(),
                           make_signed_e_approval(), DEFAULT_EXPECTED,
                           E_NOW_IN_WINDOW)
    except StageRefused:
        bad_time += 1
    check("T48", bad_time == 4,
          "时间无效或时区不一致：无时区、偏移非 +08:00、approved_at 不"
          "早于 expires_at、now 早于时间水位四种子情形均拒绝")

    # T49（A5 P1）：expected 与实际实例不一致 → 拒绝。两种子情形：
    # (a) 直接调 run_stage_e 传错 expected；(b) main_entry 走错
    # expected（run_stage_e 内部一律用收到的 expected，不读模块常量）。
    wrong_expected = ExpectedContext("DB18-S23-ISOLATION-OTHER",
                                     E_D_MARKER_VALUE)
    run49a = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval())
    try:
        run49a.run_stage_e("wal-restore", make_d_pass_marker(),
                           make_signed_e_approval(), wrong_expected,
                           E_NOW_IN_WINDOW)
        mismatch_a = False
    except StageRefused:
        mismatch_a = True
    run49b = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                           d_marker=make_d_pass_marker(),
                           e_approval=make_signed_e_approval(),
                           expected=wrong_expected)
    try:
        run49b.main_entry(FakeTransport())
        mismatch_b = False
    except StageRefused:
        mismatch_b = True
    check("T49", mismatch_a and mismatch_b
          and all(v == 0 for v in run49a.counters.values())
          and all(v == 0 for v in run49b.counters.values()),
          "expected 与实际实例不一致：直接调用与 main_entry 两种子情形"
          "均拒绝；E 操作计数器全 0")

    # ---- A5 新增测试 T50-T54（GT 第二轮独立技术审查 P0-2）----

    # T50（P0-2）：两次独立进程完整衔接 → 通过门禁。D 进程与 E 进程是
    # 两个不同的 MockScriptRun 对象，只靠磁盘快照（JSON 字符串）传递；
    # 期望上下文由已验证签名的 E 审批组装（D 标记文件是被核对的对象，
    # 不是期望值的来源）；E 审批用 D 的 marker 与 run_id 签发；样本绑
    # 定端到端一致。
    run_d50, disk50 = run_d_process(logger)
    d_marker50 = json.loads(disk50["00-审批与基线/S23认证通过.json"])
    approval50 = make_signed_e_approval(
        d_marker=d_marker50["marker"], run_id=d_marker50["run_id"])
    expected50 = _expected_from_approval(approval50)
    try:
        run_e50, result50 = run_e_process(logger, disk50, approval50,
                                          expected50, E_NOW_IN_WINDOW)
        check("T50", result50 == "entered-but-not-executed"
              and run_e50 is not run_d50
              and run_e50.d_marker is not run_d50.d_pass_marker
              and run_e50.d_marker["marker"]
              == run_d50.d_pass_marker["marker"]
              and run_e50.e_entry_invocations == 1
              and all(v == 0 for v in run_e50.counters.values()),
              "两次独立进程：D 写标记文件、E 只从文件加载（对象隔离、"
              "值一致），期望上下文由已验证签名的 E 审批组装，门禁通过、"
              "E 操作计数器全 0")
    except Exception as exc:  # noqa: BLE001
        check("T50", False, "失败：%r" % exc)

    # T51（P0-2）：E 进程自己生成新 marker（旧行为复现）→ 拒绝。建模
    # 快照 L151 在 E 进程重跑一次：新 marker 与 D 文件里的 marker 不
    # 同，验证必然失败——这正是 GT 指出的逻辑冲突。
    run_d51, disk51 = run_d_process(logger)
    d_marker51 = json.loads(disk51["00-审批与基线/S23认证通过.json"])
    buggy_expected51 = ExpectedContext(
        E_INSTANCE, _fresh_sample_marker("E"), E_RUN_ID)
    approval51 = make_signed_e_approval(
        d_marker=d_marker51["marker"], run_id=d_marker51["run_id"])
    try:
        run_e_process(logger, disk51, approval51, buggy_expected51,
                      E_NOW_IN_WINDOW)
        check("T51", False, "E 自生成新 marker 未被拒绝")
    except StageRefused:
        check("T51", True,
              "E 自生成新 marker：与 D 文件里的 marker 不一致，拒绝——"
              "复现 GT 指出的 D/E 两次独立运行逻辑冲突")

    # T52（P0-2）：D 标记文件途中被改 → 拒绝。两种子情形：(a) marker
    # 被改；(b) 基线摘要被改。
    run_d52, disk52 = run_d_process(logger)
    d_marker52 = json.loads(disk52["00-审批与基线/S23认证通过.json"])
    approval52 = make_signed_e_approval(
        d_marker=d_marker52["marker"], run_id=d_marker52["run_id"])
    expected52 = _expected_from_approval(approval52)
    tampered52 = 0
    for field, bad_value in (
            ("marker", "S23-tampered00000000000000000000000"),
            ("baseline_sha256", "TAMPERED-BASELINE")):
        disk_t = dict(disk52)
        tampered_marker = dict(d_marker52)
        tampered_marker[field] = bad_value
        disk_t["00-审批与基线/S23认证通过.json"] = json.dumps(
            tampered_marker, ensure_ascii=False, sort_keys=True)
        try:
            run_e_process(logger, disk_t, approval52, expected52,
                          E_NOW_IN_WINDOW)
        except StageRefused:
            tampered52 += 1
    check("T52", tampered52 == 2,
          "D 标记文件途中被改：marker 被改、基线摘要被改两种子情形均"
          "拒绝")

    # T53（P0-2）：恢复库样本被换 → 拒绝（样本绑定）。两种子情形：
    # (a) 恢复库里没有 D 的 marker 的样本行；(b) 行在、内容与 D 证据
    # 不符。
    run_d53, disk53 = run_d_process(logger)
    d_marker53 = json.loads(disk53["00-审批与基线/S23认证通过.json"])
    approval53 = make_signed_e_approval(
        d_marker=d_marker53["marker"], run_id=d_marker53["run_id"])
    expected53 = _expected_from_approval(approval53)
    swapped53 = 0
    disk53a = dict(disk53)
    disk53a["04-备份与恢复/S23恢复验证.db样本.json"] = json.dumps(
        {"S23-other0000000000000000000000000000":
         _sample_rows_for("S23-other0000000000000000000000000000")},
        ensure_ascii=False, sort_keys=True)
    try:
        run_e_process(logger, disk53a, approval53, expected53,
                      E_NOW_IN_WINDOW)
    except StageRefused:
        swapped53 += 1
    disk53b = dict(disk53)
    disk53b["04-备份与恢复/S23恢复验证.db样本.json"] = json.dumps(
        {d_marker53["marker"]: ["WRONG-COMPANY-ROW", "WRONG-LOG-ROW"]},
        ensure_ascii=False, sort_keys=True)
    try:
        run_e_process(logger, disk53b, approval53, expected53,
                      E_NOW_IN_WINDOW)
    except StageRefused:
        swapped53 += 1
    check("T53", swapped53 == 2,
          "恢复库样本被换：样本行缺失、样本行内容与 D 证据不符两种子情"
          "形均拒绝")

    # T54（P0-2）：运行实例不一致 → 拒绝。E 的期望 run_id 与 D 标记
    # 文件、E 审批均不符（跨进程的 run_id 绑定）。
    run_d54, disk54 = run_d_process(logger)
    d_marker54 = json.loads(disk54["00-审批与基线/S23认证通过.json"])
    expected54 = ExpectedContext(d_marker54["instance"],
                                 d_marker54["marker"],
                                 "S23-RUN-OTHER",
                                 d_marker54["baseline_sha256"])
    approval54 = make_signed_e_approval(
        d_marker=d_marker54["marker"], run_id=d_marker54["run_id"])
    try:
        run_e_process(logger, disk54, approval54, expected54,
                      E_NOW_IN_WINDOW)
        check("T54", False, "运行实例不一致未被拒绝")
    except StageRefused:
        check("T54", True,
              "运行实例不一致：E 的期望 run_id 与 D 标记文件、E 审批均"
              "不符，拒绝")

    # ---- A5 新增测试 T55-T60（GT 第二轮独立技术审查 P0-3）----

    # T55（P0-3）：finally 对账失败 → 不留 D PASS 标记。正式库前后
    # 对账失败时抛错，标记写不到；另加登录本身失败子情形，同样不留
    # 标记。
    t55 = FakeTransport()
    c55 = LoopbackClient(t55, logger)
    run55 = MockScriptRun(t55, logger, mode="auth-only",
                          fail_baseline=True)
    try:
        run55.main_entry(c55)
        base_ok = False
    except StageRefused:
        base_ok = (run55.d_pass_marker is None
                   and not run55.baseline_checked)

    class FailingLoginClient:
        def login(self):
            raise AuthRejected("登录失败（模拟）")

        def get_overview(self):
            raise AssertionError("登录失败后不应到达 overview")

        def clear(self):
            pass

    run55b = MockScriptRun(FakeTransport(), logger, mode="auth-only")
    try:
        run55b.run_auth_only(FailingLoginClient())
        login_ok = False
    except AuthRejected:
        login_ok = run55b.d_pass_marker is None
    check("T55", base_ok and login_ok,
          "finally 对账失败、登录本身失败两种子情形：均抛错且磁盘上无"
          " D 通过标记")

    # T56（P0-3）：服务停止失败 → 不留 D PASS 标记。
    t56 = FakeTransport()
    c56 = LoopbackClient(t56, logger)
    run56 = MockScriptRun(t56, logger, mode="auth-only", fail_stop=True)
    try:
        run56.main_entry(c56)
        check("T56", False, "服务停止失败未报错")
    except StageRefused:
        check("T56", run56.d_pass_marker is None
              and not run56.instance_stopped,
              "服务停止失败：抛错且磁盘上无 D 通过标记；实例未标记为"
              "已停止")

    # T57（P0-3）：配置恢复失败 → 不留 D PASS 标记。
    t57 = FakeTransport()
    c57 = LoopbackClient(t57, logger)
    run57 = MockScriptRun(t57, logger, mode="auth-only",
                          fail_config_restore=True)
    try:
        run57.main_entry(c57)
        check("T57", False, "配置恢复失败未报错")
    except StageRefused:
        check("T57", run57.d_pass_marker is None
              and not run57.config_restored,
              "配置恢复失败：抛错且磁盘上无 D 通过标记；配置未标记为"
              "已恢复")

    # T58（P0-3 旧顺序对照）：A4 参考实现 L330-334 的顺序——try 内先
    # 写标记再 return，finally 后对账。对账失败时仍抛错，但磁盘上已留
    # 下 result=pass 的错误标记。本测试“通过”即证明该缺陷存在（对照
    # 证明，不在正常路径调用旧顺序）。
    t58 = FakeTransport()
    c58 = LoopbackClient(t58, logger)
    run58 = MockScriptRun(t58, logger, mode="auth-only",
                          fail_baseline=True)
    try:
        run58.run_auth_only_old_order(c58)
        old_raised = False
    except StageRefused:
        old_raised = True
    check("T58", old_raised and run58.d_pass_marker is not None
          and run58.d_pass_marker.get("result") == "pass",
          "旧顺序对照：先写标记再 finally，对账失败后仍抛错，但磁盘上"
          "已留下 result=pass 的错误标记——证明 A4 参考实现 L330-334"
          " 的顺序缺陷")

    # T59（P0-3）：全部清理与对账成功 → 才写 D 通过标记，内容六项齐全。
    t59 = FakeTransport()
    c59 = LoopbackClient(t59, logger)
    run59 = MockScriptRun(t59, logger, mode="auth-only")
    try:
        result59 = run59.main_entry(c59)
        m59 = run59.d_pass_marker
        check("T59", result59 == {"auth": "pass"}
              and m59 is not None
              and m59.get("stage") == "D"
              and m59.get("result") == "pass"
              and m59.get("marker") == _fresh_sample_marker("D")
              and m59.get("instance") == E_INSTANCE
              and m59.get("run_id") == E_RUN_ID
              and m59.get("baseline_sha256") == FORMAL_BASELINE_SHA256
              and run59.baseline_checked
              and run59.instance_stopped
              and run59.config_restored,
              "全部清理与对账成功后才写 D 通过标记：标记内容六项齐全"
              "（stage/result/marker/instance/run_id/基线摘要），返回"
              "仍为 {'auth': 'pass'}")
    except Exception as exc:  # noqa: BLE001
        check("T59", False, "失败：%r" % exc)

    # T60（P0-3）：标记写入本身失败 → 不留有效标记（清理与对账本身
    # 已成功，但写标记失败即抛错，磁盘上无有效标记）。
    t60 = FakeTransport()
    c60 = LoopbackClient(t60, logger)
    run60 = MockScriptRun(t60, logger, mode="auth-only",
                          fail_marker_write=True)
    try:
        run60.main_entry(c60)
        check("T60", False, "标记写入失败未报错")
    except StageRefused:
        check("T60", run60.d_pass_marker is None
              and run60.baseline_checked,
              "标记写入失败：抛错且磁盘上无有效标记；清理与对账本身已"
              "成功")

    return results


def main():
    print("S23 A5 修订版纯模拟：Set-Cookie 提取、同一回环实例认证及 D/E 确定性隔离")
    print("时间：%s CST；Python：%s；范围：纯模拟，不触网、不启动服务"
          % (datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
             sys.version.split()[0]))
    print("依据：快照源码（提交 724910d8）；假凭据仅为占位符；"
          "以下输出已脱敏，不含凭据原文。")
    print("范围声明：本模拟只建模登录 + overview 与 D/E 入口门禁，"
          "不建模 WAL/备份/恢复的真实执行；D/E 各有各的批，不自动跨越。"
          "模拟建模的是 MockScriptRun，不是真实修改后的脚本；"
          "60/60 不能升级为真实脚本安全验收通过。")
    print("-" * 70)
    buf = io.StringIO()
    with redirect_stdout(buf):
        results = run_tests()
    captured = buf.getvalue()
    # T13：运行输出全文不含凭据原文，也不含测试私钥（测试私钥只存内存，
    # 永不打印；此处逐项核对输出文本）。
    t13_ok = (FAKE_TOKEN not in captured
              and _KAI_TEST_SK.hex() not in captured
              and _GT_TEST_SK.hex() not in captured)
    sys.stdout.write(captured)
    print("T13 %s：运行输出全文不含凭据原文与测试私钥"
          % ("PASS" if t13_ok else "FAIL"))
    results.append(("T13", t13_ok, "运行输出全文不含凭据原文与测试私钥"))
    passed = sum(1 for _n, ok, _d in results if ok)
    total = len(results)
    print("-" * 70)
    print("汇总：%d/%d 通过；退出码 %d" % (passed, total, 0 if passed == total else 1))
    if passed != total:
        print("失败即停止：存在未通过项，不进入下一阶段。")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
