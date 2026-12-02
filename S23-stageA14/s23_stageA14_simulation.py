#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
S23 A14 修订版纯模拟测试：recover() .tmp 并发安全、认领锁与接管意向短写检测
================================================================================
修订依据：GT 第十二轮 A13 独立审查（2026-12-03 00:50 用户贴回全文；
A13 六份交付物全部核实，SHA-256 独立复算 6/6 一致，155/155 模拟结果接受；
两项指定 P1 修订通过、T153 修订通过、T154/T155 通过；差距 A 有条件接受
（模拟层接受，真实部署时须有明确人工恢复告警映射）；但新增 P1（recover()
.tmp 并发安全不通过）与两处短写待修，整体暂缓签署，增加 A14 两项 P1 与
一项 P2 补充；A14 交 GT 第十三轮独立审查）。
本次为 A13 补充修订，只做技术方案、模拟代码和纯模拟测试。
GT 特别要求：新增测试必须针对真实发现的控制流和竞争窗口，不得为了凑
测试数量而增加无效测试。本次先检查控制流与竞争窗口（见修订版技术调查
报告第一节），再增加测试；跨进程测试必须用真实子进程，不得用线程代替进程。
相对 A13 的修订点（GT 第十二轮独立审查，2 项 P1 + 1 项 P2）：
- P1（recover() .tmp 并发安全）：A13 recover() 的 .tmp 清理位于状态分支之
  外，live/expired-live/absent 状态下在未取得互斥锁时仍清理 .tmp；与正在
  执行的 claim_approval()（.tmp 写认领记录 + fsync + os.replace 原子落盘）
  存在竞争，可能误删正在写入的认领 .tmp。修法：.tmp 清扫收进新方法
  _cleanup_stale_tmp_files()——持专用 .tmp 互斥锁（claim-tmp.lock，与续租/
  接管互斥锁是两个独立文件，互不阻塞）、持锁后立即重读认领锁状态、
  live/expired-live/unparseable 一律跳过、逐文件改名到唯一垃圾名再删；
  claim_approval() 的 .tmp 写 + fsync + replace 也改走同一专用 .tmp 互斥锁
  串行化（首轮模拟证实：共用续租/接管互斥锁会使卡住的续租线程堵住认领，
  T112 回归失败；专用锁只串行化认领与清扫），释放失败以 StageRefused
  拒绝（认领记录已落盘不可撤销）。新增 T156、
  T157（活动锁 / expired-live 下正在写入的 .tmp 不得删）、T160（absent
  状态并发新建认领锁与 .tmp 清理竞争）、T161（claim_approval 互斥锁
  释放失败）。
- P1（认领锁短写）：acquire_lock() L2630 os.write(fd, payload) 后未检查
  长度，静默短写可能导致无效认领锁、函数仍返回 True。修法：写入后检查
  written == len(payload)，短写一律按写入失败处理（走身份核验清理流程、
  无法确认身份时保留现场报人工恢复、不返回 True），新增注入档
  "write-short" 与测试 T158。
- P2（接管意向短写）：_takeover_lock() L2855 os.write() 返回值直接丢弃，
  意向文件可能截断、造成接管意向残留。修法：同上，写入后检查长度，短写
  按失败处理并清理自建意向残留，新增注入档 fail_intent_write_mode =
  "write-short" 与测试 T159。
- T01–T155 全部保留；T102/T113 断言不得修改；A13 六份原始证据未动。

A13 修订点回顾（GT 第十一轮，历史记录，本轮未改）：
1. P1-1 os.write() 短写检测（核实属实，见报告第一节）：A12 _mutex_acquire()
   written = os.write(fd, payload) 后没有任何 written == len(payload) 检查；
   静默短写（只写部分字节、不抛异常、fsync 正常）仍会返回 token 宣称成功，
   锁文件实为截断 JSON。本轮在 os.write() 后立即检查 written != len(payload)
   一律按写入失败处理，抛 OSError 走现有 except → _cleanup_residual_mutex()
   身份核验清理流程；无法确认身份时保留现场、报告人工恢复；绝不返回 token。
   新增注入档 "write-short"（只写前 10 字节且不抛异常）与 T154。
2. P1-2 recover() 互斥锁安全门（核实属实，见报告第一节）：A12 DiskClaimStore.
   recover() 只检查 mutex_release_failed、不检查 acquired，失败后仍继续创建
   意向并 os.unlink(self.lock_path)；T153(b) 把该行为断言为正确。本轮在
   recover() 内设前置安全门：acquired=False 或 mutex_release_failed=True
   时立即停止恢复，不得删除 claim.lock（亦不做意向创建与 .tmp 清理，全部
   留待下次成功取得互斥锁后的恢复处理），动作清单记拒绝标记并明确人工恢复；
   只有 acquired=True 且 mutex_release_failed=False 才继续后续恢复。T153
   按 GT 明令修订断言（旧断言/新断言/改动理由见报告第一节与 Diff），新增
   T155（独立进程持互斥锁期间启动 recover() 的竞争测试）。
3. 其余保留：T01–T152 全部保留；T102/T113 断言保留，不再回退；
   T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留；
   Linux flock 不得冒充 Windows 命名互斥锁验收。

A12 修订点回顾（GT 第十轮，历史记录，本轮未改）：
1. P1-1 互斥锁自身写入失败：_mutex_acquire() 在 O_EXCL 创建互斥锁文件
   之后，os.write()/os.fsync() 只有 finally 关 fd，没有 except，写失败
   同样留残留互斥锁文件（A11 报告第一节（五）的附带发现，本轮正式修）。
   本轮增加故障注入与残留互斥锁清理 _cleanup_residual_mutex()：复用 A11
   _cleanup_residual_lock() 的身份核实思路（inode/dev 一致 + 内容身份），
   按互斥锁文件内容结构（owner_pid/nonce/at）重写核对逻辑；只允许身份
   核实后清理本进程本次创建的残留互斥锁；部分写入无法确认身份时保留现场
   并报告人工恢复；绝不删他人锁；不重试。新增 T147–T150（四子情形：
   写前失败、部分写入、fsync 失败、清理前他进程替换）。
2. P1-2 全部互斥锁释放点必须检查结果：A11 只修了 _restore_config()，
   _cleanup_stale_intent()、_takeover_lock()、renew_lease() 三处
   _mutex_release() 返回值仍未检查。本轮建立统一释放结果处理机制
   _mutex_release_checked(token, context)：所有生产调用点只走本函数，
   释放失败记入统一台账 mutex_release_failures（按调用点 context 记），
   由各调用方按自身语义处置——续租/接管不得报告正常成功（原操作已完成
   时保留实际操作结果、同时报告互斥保护未正常释放）、原始异常不被掩盖、
   释放失败明确人工恢复条件。_restore_config() 纳入统一机制（不再留两套
   规则）；acquire_lock() 在接管后核对释放标志；recover() 把意向清理的
   释放失败记入动作清单；续租线程经 LeaseRenewer.error / stop_renewal()
   感知。新增 T151–T153（续租、接管、意向清理三个调用点）。
3. 其余保留：T01–T146 全部保留；T102/T113 新断言保留，不再回退；
   T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留；
   Linux flock 不得冒充 Windows 命名互斥锁验收。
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

相对 A5（s23_stageA5_simulation.py，60/60）的修订点（GT 第四轮独立审查，共 5 项）：
1. P0-1 公钥信任根（核实属实，见报告第一节）：A5 修正方案
   load_approval_trust()（L445-471）直接读 (base / "S23-审批公钥.json")
   生成 Ed25519PublicKey，全程没有计算 SHA-256、没有与任何独立登记
   值比对；报告里“SHA-256 已登记”只是对基线文件哈希已记入证据清单
   的陈述，不是运行时的验证步骤。A5 模拟代码里根本没有
   load_approval_trust()——信任材料以内存对象传入，该缺口在 A5 从未
   被建模、从未被测试。攻击者同时替换公钥文件与审批文件并用自生成
   私钥签名，验签会通过（自签自验）。本修订：两把公钥分别登记可信
   SHA-256 指纹，指纹来自独立受保护基线目录（指纹文件本身的 SHA-256
   由部署登记摘要核对，公钥文件与指纹文件不在同一可写目录）；E 入口
   加载公钥后先验证指纹、再验签；公钥轮换须凯哥与 GT 双签名（轮换
   记录由双方用旧私钥签名，旧公钥轮换后失效）。新增 T61–T67 证明，
   含攻击者自签自验对照 T67（无指纹检查时攻击者验签会通过）。
2. P0-2 审批单次使用并发（核实属实，见报告第一节）：A5 修正方案
   run_stage_e()（L254-258）顺序是“查已用 → 内存 set 记已用 →
   save_trust() 写回”；save_trust()（L469-480）是普通 write_text
   （截断写，无锁、无原子改名）；A5 模拟 run_stage_e()（L1176）
   只在内存 set 里 add。真实 E 是独立进程，GT 的 T1–T7 时序成立：
   两边都读到“未用”、都验签通过、都写入已用记录、都可能进入 E。
   本修订：DiskClaimStore——claim.lock 独占锁文件（O_EXCL 创建，
   120 秒租约，过期可打破，无法解析拒绝）+ claims/<approval_id>.json
   原子认领（临时文件 + fsync + os.replace）；锁在整个 E 操作期间
   保持，认领在锁内重读后写入，写入失败即停止；恢复程序打破过期锁、
   清理临时文件、不删合法认领记录。新增 T68–T76 证明，含 8 个真实
   工作进程并发 T69 与 8 线程并发 T70（不是两个顺序调用）。
3. P1-1 撤销清单（核实属实，见报告第一节）：S23-E审批撤销.json
   只是普通 JSON，加载时只 json.loads 成 set，无签名、无链、无防删。
   本修订：撤销记录哈希链（prev_hash + entry_hash），每条须凯哥与
   GT 双人签名；加载时逐条核对 prev_hash、双人 revoked_by、双签名、
   entry_hash 重算与链头哈希，任一不符即拒绝（fail-closed）。新增
   T77–T80 证明。
4. P1-2 时间水位（核实属实，见报告第一节）：S23-时间水位.json
   只是普通 JSON，孤立时间值，写回普通 write_text。本修订：
   WatermarkStore 哈希链（value_iso + prev_hash + record_hash），
   缺失/损坏/篡改一律拒绝（须双批准重建基线，不猜旧值），写水位时
   崩溃留下的 .tmp 丢弃后用最后一次好记录；水位值防篡改最终依赖
   操作系统访问控制（Owner 与 ACL 由 C 阶段静态检查核对），哈希链
   保证“改了能发现”。新增 T81–T84 证明。
5. P1-3 run_id 分支（核实属实，见报告第一节）：A5 修正方案 main()
   （约 L515）在分支前生成 run_id = "S23-RUN-" + uuid.uuid4().hex，
   与注释“E 只读取 D 的 run_id、不生成新值”不一致；--wal-restore
   模式下生成的 run_id 无人用。本修订：只在 D 分支生成一次，E 分支
   只从 D 标记与已验证审批加载，不生成新值；run_id 不符即拒绝。
   新增 T85–T86 证明（含生成计数器，确定性派生保证重跑输出一致）。
6. A5 的 60 项测试全部保留（T01–T60，T13 仍在 main() 里核对输出
   脱敏）；新增 T61–T86 共 26 项，总计 86 项。

证据边界（GT 第四轮复审第五节与第二轮独立技术审查第二节，本修订必须说清）：
本模拟建模的是 MockScriptRun，而不是实际修改后的 run_s23_once.py。
86/86 证明的是模拟客户端逻辑与入口门禁逻辑，不能升级为真实脚本
安全验收通过。真实脚本的入口参数、异常处理、审批文件读取链路、
argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均
尚未实际验证（见报告第二节第 4 项与第八节对照表）。两进程模拟
（T50–T54）建模的是“只传 JSON 文件字符串”的进程隔离，不是真实的
操作系统进程；D 标记写入时机模拟（T55–T60）建模的是清理步骤的成
功/失败顺序，不是真实的磁盘写入与进程退出语义。直接调用的门禁测试
（T23/T31/T33c）中样本绑定核对仅在提供恢复证据时执行；两进程完整
测试 T50 对样本绑定做端到端证明；真实脚本里样本绑定是强制的，证据
文件缺失即拒绝（见修正方案第六节）。
新增建模边界（A6）：多进程并发测试（T69）建模的是真实操作系统进程
（fork/spawn），但认领存储在临时目录，不是真实部署目录；撤销链与
水位链建模的是文件格式与验证逻辑，不是真实部署目录的访问控制
（Owner 与 ACL 由 C 阶段静态检查核对，见修正方案静态检查表 S23–S27）；
run_id 分支测试（T85–T86）建模的是分发逻辑，不是真实 argparse 执行；
指纹加载测试（T64–T65）建模的是指纹文件完整性核对，不是真实部署
时登记摘要的传递链路（登记摘要须由凯哥与 GT 在部署时双人确认）。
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

运行：python3 -B s23_stageA13_simulation.py
退出码：全部通过为 0，任一失败为 1（失败即停止）。
"""

import fcntl
import hashlib
import io
import json
import logging
import multiprocessing
import os
import re
import signal
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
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
                 watermark=None, fingerprints=None,
                 fingerprint_baseline_digest=None):
        self.public_keys = dict(public_keys)
        self.revoked_ids = set(revoked_ids or ())
        self.consumed_ids = set(consumed_ids or ())
        self.watermark = watermark
        # A6 P0-1：两把公钥的可信 SHA-256 指纹（独立受保护基线登记，
        # 见 load_trusted_fingerprints）。None 表示未登记——此时
        # verify_trust_root 必须拒绝，不默认通过。A5 的信任对象没有
        # 这一项，公钥文件被换也发现不了。
        self.fingerprints = (dict(fingerprints) if fingerprints is not None
                             else None)
        # A6 P0-1：指纹文件本身的 SHA-256 摘要（部署登记值），
        # 用于核对指纹文件在加载时未被篡改。
        self.fingerprint_baseline_digest = fingerprint_baseline_digest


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


class _TeardownLockLost(StageRefused):
    """收尾期间失锁（A9 P0-1）：恢复配置写操作前再复核 fencing 失败时
    抛出，由 _safe_teardown() 转入失锁分支；是 StageRefused 子类，
    语义仍是“拒绝、须人工恢复”，不另设异常类型。"""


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
    各步骤失败，正常路径全为 False。
    A6 改（GT 第四轮 P0-1）：E 入口验签前先验信任根——enforce_trust_root
    为 True 时 run_stage_e() 先调用 verify_trust_root()（公钥 SHA-256
    须等于独立登记指纹，指纹集合规范摘要须等于加载时登记的基线摘要），
    再核对 D 标记与 E 审批。默认值 False 只为让 T01–T60 原样通过
    （A5 回归）；真实脚本无此开关，指纹验证在 load_approval_trust()
    内无条件执行。
    A6 改（GT 第四轮 P0-2）：run_stage_e() 接 claim_store 时，锁在
    整个 E 操作期间保持（acquire → finally 释放），认领在锁内重读后
    原子写入；写入失败即停止。接 watermark_store 时，水位先从磁盘
    同步（缺失/损坏/篡改即拒绝），再在锁内原子推进；无存储时走内存
    水位（A5 旧形态）。
    A6 改（GT 第四轮 P1-3）：run_id 只在 D 分支生成（见
    run_d_process_with_run_id 与 script_main_dispatch）；E 分支只从
    D 标记与已验证审批加载，不生成新值。"""

    def __init__(self, transport, logger, mode, d_marker=None,
                 e_approval=None, now=None, expected=None, trust=None,
                 fail_stop=False, fail_config_restore=False,
                 fail_baseline=False, fail_marker_write=False,
                 restored_sample=None, expected_sample=None,
                 enforce_trust_root=False, claim_store=None,
                 watermark_store=None, watermark_history=None,
                 config_path=None):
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
        # A6 P0-1：强制信任根验证（默认 False 只为 A5 回归；真实脚本
        # 无此开关，指纹验证在 load_approval_trust() 内无条件执行）。
        self.enforce_trust_root = enforce_trust_root
        # A6 P0-2：磁盘认领存储（跨进程可见）；None 时走内存 set（A5
        # 旧形态，仅回归用）。
        self.claim_store = claim_store
        # A6 P1-2：磁盘水位存储（哈希链）；None 时走内存水位（A5 旧形态）。
        self.watermark_store = watermark_store
        # A8 P1-1：水位历史链（WatermarkHistory）接入 E 主流程；提供时
        # run_stage_e 用它（全链验证 + 双链头核对），否则沿用旧
        # WatermarkStore（T01–T102 回归）。
        self.watermark_history = watermark_history
        # A9 P0-1：配置恢复写操作建模——config_path 给定时
        # _restore_config 真实写文件（原始值）；config_restore_writes
        # 记写操作次数（供 T125 断言“配置写操作恰好只发生一次”）。
        self.config_path = config_path
        self.config_restore_writes = 0
        # A11 P1-2：互斥锁释放结果记录——config_mutex_release_failed 为真
        # 表示 _restore_config 的 finally 里 _mutex_release() 返回 False
        # （互斥保护未干净结束）；fail_restore_mutex_release 为测试注入
        # （仅测试用）：为真时模拟释放失败（不实际调 _mutex_release，
        # 互斥锁文件仍在，与真实释放失败一致）。
        self.config_mutex_release_failed = False
        self.fail_restore_mutex_release = False
        # A8 P0-1/P0-3：锁未正常释放 / 释放失败的记录（供测试与上报断言）。
        self.lock_left_unreleased = False
        self.lock_release_failed = False
        # A8 P0-3：最近一次启动的续租线程（测试用：确认线程真正退出）。
        self.last_renewer = None
        # A9 P0-1：收尾失锁记录（GT 第七轮）：teardown_lost_lock 为真
        # 表示收尾期间复核发现锁已易主/过期/读不到；teardown_lock_lost_at
        # 记失锁被发现的步骤；teardown_baseline_untrusted 为真表示
        # 正式库对账是在失锁后只读执行的、结论不可作为本 run 的通过证据；
        # config_restore_skipped 为真表示恢复配置因失锁被跳过。
        self.teardown_lost_lock = False
        self.teardown_lock_lost_at = None
        self.teardown_baseline_untrusted = False
        self.config_restore_skipped = False
        # A9 P0-1：收尾 fencing 复核用的本 run 身份，由 run_stage_e()
        # 在调 _safe_teardown() 前写入。
        # A10 P0-1：teardown_state 记录四态之一（never-acquired /
        # acquired / acquired-init-failed / lost-during-execution /
        # no-lock-memory），供测试与上报断言；初始 None，run_stage_e()
        # 入口即置为 never-acquired（或 no-lock-memory）。
        self._teardown_run_id = None
        self._teardown_fencing = None
        self.teardown_state = None
        self._in_teardown = False
        # A9 测试钩子（默认 None 即无操作；真实脚本里不存在）：
        # _teardown_step_hook(step)：每步收尾开始前调用（T123/T127
        # 用它在指定步骤前偷锁）；_restore_config_hook()：恢复配置
        # 写操作前调用（T125 用它在写操作执行中途偷锁并改写配置）。
        # A10 测试钩子：_restore_config_after_check_hook()：恢复配置
        # 首次 fencing 复核通过后、写临时文件前调用（T141/T142 用它
        # 确定性制造检查通过后的竞争窗口）。
        self._teardown_step_hook = None
        self._restore_config_hook = None
        self._restore_config_after_check_hook = None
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
        # A7 P0-1：模拟 E 操作日志与安全收尾日志（供新测试断言）。
        self.e_op_log = []
        self.teardown_log = []
        self.teardown_errors = []

    def _e_op(self, name):
        # 仅计数，不执行任何真实操作（模拟内 E 操作永不执行）。
        self.counters[name] += 1

    def _stop_instance(self):
        """建模 finally 第一步：停实例（快照 stop(pair)）。失败注入
        时抛错，模拟服务停止失败。A9 P0-1：真实脚本里停实例须按已记录
        的本进程 PID 停我们自己的子进程，不按名、不按端口；失锁后仍可
        执行（只影响本 run 自己的子进程，不与新持有者冲突）。"""
        if self.fail_stop:
            raise StageRefused("服务停止失败：实例未能停止（失败即停止）")
        self.instance_stopped = True

    def _restore_config(self):
        """建模 finally 第二步：恢复配置（快照 config.write_bytes(
        original)）。失败注入时抛错，模拟配置恢复失败。
        A9 P0-1：收尾期间执行时，写操作前再复核一次 fencing——锁在写
        操作执行中途被偷时，本步的写操作不得覆盖新持有者的配置，抛
        _TeardownLockLost 转入失锁分支。config_path 给定时才真实写文件
        （只写原始值 "ORIGINAL"，临时文件 + os.replace），否则只置标志
        （T01–T122 回归）；写操作次数记 config_restore_writes
        （供 T125 断言“配置写操作恰好只发生一次”）。
        A10 P0-2（GT 第八轮）：检查与写入必须原子——fencing 复核、写临时
        文件、替换前再复核、os.replace、写后复核，全部在续租/接管共用的
        同一互斥锁（claim.lock.mutex）临界区内完成；互斥锁获取超时、任一
        复核失败都拒绝写操作、转人工恢复，不写、不覆盖。_restore_config_
        after_check_hook（仅测试用）在首次复核通过后、写临时文件前调用，
        供 T141/T142 确定性制造竞争窗口。非协作进程直接改目录仍须 ACL
        防护（A9 已披露）；替换前再复核与写后复核之间的残余窗口只有一个
        os.replace 系统调用，写后复核能检出、但只能报人工恢复，不能把
        已覆盖的值找回来——见修正方案第九节。"""
        # A11 P1-2：每次恢复配置前复位释放失败标志（单次调用独立断言）。
        # A12 P1-2：释放走统一机制 _mutex_release_checked（调用点
        # "restore-config"），释放失败同时记入 store 的统一台账。
        self.config_mutex_release_failed = False
        if self._restore_config_hook is not None:
            self._restore_config_hook()
        if self.fail_config_restore:
            raise StageRefused("配置恢复失败：auth_config.json 未能恢复"
                               "（失败即停止）")
        use_mutex = (self._in_teardown and self.claim_store is not None
                     and self.config_path is not None)
        mutex_token = None
        try:
            if use_mutex:
                try:
                    mutex_token = self.claim_store._mutex_acquire(
                        timeout=5.0)
                except StageRefused as exc:
                    raise _TeardownLockLost(
                        "恢复配置互斥保护获取失败：%s，写操作拒绝，须人工恢复"
                        "（失败即停止）" % (exc,))
            if self._in_teardown and not self._check_teardown_fencing():
                raise _TeardownLockLost("恢复配置写操作前失锁：不得覆盖新持有者"
                                       "的配置，须人工恢复（失败即停止）")
            if self._restore_config_after_check_hook is not None:
                self._restore_config_after_check_hook()
            if self.config_path is not None:
                tmp_path = self.config_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write("ORIGINAL")
                    f.flush()
                    os.fsync(f.fileno())
                if use_mutex and not self._check_teardown_fencing():
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                    raise _TeardownLockLost(
                        "恢复配置替换前失锁：临时文件已丢弃，不得覆盖新持有者"
                        "的配置，须人工恢复（失败即停止）")
                os.replace(tmp_path, self.config_path)
                self.config_restore_writes += 1
                if use_mutex and not self._check_teardown_fencing():
                    raise _TeardownLockLost(
                        "恢复配置写后失锁：替换已发生但锁状态不可信，须人工恢复"
                        "（失败即停止）")
            self.config_restored = True
        finally:
            if mutex_token is not None:
                if self.fail_restore_mutex_release:
                    # A11 P1-2 测试注入（仅测试用）：模拟释放失败——不实际
                    # 调 _mutex_release，互斥锁文件仍在，与真实释放失败一致。
                    # A12 P1-2：注入分支同样记入统一台账（调用点 restore-config）。
                    released = False
                    self.claim_store._note_mutex_release_failure(
                        "restore-config")
                else:
                    # A12 P1-2：纳入统一释放结果处理机制（见
                    # DiskClaimStore._mutex_release_checked），不再直接调
                    # _mutex_release() 后丢弃返回值。
                    released = self.claim_store._mutex_release_checked(
                        mutex_token, "restore-config")
                if not released:
                    # A11 P1-2：释放失败必须记录，不得悄悄当成功。
                    self.config_mutex_release_failed = True
        if self.config_mutex_release_failed:
            # A11 P1-2：写操作本身已成功、仅互斥锁释放失败时，在此处拒绝；
            # 若写操作中途已抛错，异常已穿出、此处走不到，主异常仍为写失败，
            # 释放失败只记标志供审计，运行结果同样为拒绝。
            raise StageRefused("恢复配置互斥锁释放失败：互斥保护未干净结束，"
                               "须人工恢复（失败即停止）")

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

    def _read_lock_fencing(self, run_id):
        """取锁后读回 fencing（A7）：接管后 fencing 可能大于 1，须以
        实际锁文件为准，不假设为 1。归属不符即拒绝。"""
        try:
            with open(self.claim_store.lock_path, "rb") as f:
                owner = json.loads(f.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise StageRefused("取锁后读 fencing 失败：%r（失败即停止）"
                               % (exc,))
        if (owner.get("run_id") != run_id
                or owner.get("owner_pid") != os.getpid()):
            raise StageRefused("取锁后锁归属不符（失败即停止）")
        return owner.get("fencing")

    def _run_e_phase(self, op, run_id, fencing):
        """执行一步模拟 E 操作（A7 P0-1）：执行前复核 fencing——锁已
        易主或租约已过期即停止，旧进程不能在失去锁后继续执行 E。
        操作只记入操作日志与计数器，不碰真实 WAL/数据库/服务。
        op 可为阶段名（E_OPERATIONS 之一）或可调用对象（抛错即模拟
        该步失败）。"""
        if self.claim_store is not None:
            self.claim_store._assert_fencing(run_id, fencing)
        if callable(op):
            op()
            name = getattr(op, "__name__", "phase")
        else:
            name = op
            if name in self.counters:
                self._e_op(name)
        self.e_op_log.append(name)
        self._log.info("E 操作（模拟）：%s" % (name,))

    def _check_teardown_fencing(self):
        """收尾 fencing 复核（A9 P0-1，GT 第七轮；A10 P0-1 改 fail-closed）：
        重读锁文件，核对 run_id + fencing 与本 run 一致且租约未过期；
        无 claim_store（内存模式，根本没有锁文件）时返回 True（无锁可失）；
        claim_store 存在而收尾身份缺失（run_id 或 fencing 为 None）时返回
        False——fencing=None 不是“无锁可失”，而是“无法证明持有锁”，必须
        按失锁处理。A9 旧逻辑（身份缺失返回 True）是危险的默认放行，本轮
        改写（GT 第八轮 P0-1）。读不到、身份不符、租约过期任一成立即返回
        False（失锁，fail-closed）。复核失败不抛错，由 _safe_teardown()
        按失锁分支处理。"""
        if self.claim_store is None:
            # 内存模式：根本没有锁文件，无锁可失（T01–T86 回归路径）。
            return True
        if self._teardown_run_id is None or self._teardown_fencing is None:
            # A10 P0-1 fail-closed：身份缺失绝不能默认通过。
            return False
        try:
            self.claim_store._assert_fencing(self._teardown_run_id,
                                             self._teardown_fencing)
        except Exception:  # noqa: BLE001
            return False
        return True

    def _teardown_lost_step(self, step, fn, errors):
        """失锁分支下的一步收尾（A9 P0-1）：停实例仍可执行（按 PID）；
        恢复配置跳过；正式库对账只读执行、结论记不可信。"""
        if step == "停实例":
            try:
                fn()
                self.teardown_log.append(step)
            except Exception as exc:  # noqa: BLE001
                errors.append("%s失败：%r" % (step, exc))
        elif step == "恢复配置":
            self.config_restore_skipped = True
        else:  # 正式库对账：只读，结论不可信
            try:
                fn()
                self.teardown_log.append(step)
                self.teardown_baseline_untrusted = True
            except Exception as exc:  # noqa: BLE001
                errors.append("%s失败：%r" % (step, exc))

    def _safe_teardown(self, allow_config_restore=True):
        """E 安全收尾（A9 P0-1 重构，GT 第七轮）：停实例 → 恢复配置 →
        正式库前后对账；每步之前都做 fencing 复核（重读锁文件，核对
        run_id + fencing 与本 run 一致、租约未过期），复核失败即进入
        失锁收尾分支。失锁后的允许操作边界（逐项论证，见修正方案）：
        - 停实例：仍可执行——只按已记录的本进程 PID 停我们自己的子
          进程（不按名、不按端口），只影响本 run 自己的子进程，不与
          新持有者冲突；
        - 恢复配置：必须停——恢复配置是写操作，会覆盖新持有者已为其
          run 改好的配置；
        - 正式库对账：只读（SHA + mtime 比对）仍可执行，但结论只能
          记为“失锁后只读复核、结论不可作为本 run 的通过证据”，不得
          记为 PASS（teardown_baseline_untrusted=True）。
        失锁后一律不得报告成功：收尾错误清单非空，run_stage_e() 据
        此以 StageRefused（须人工恢复）拒绝，即使 E 五步已成功；不
        得删除或覆盖他人的锁；无法确认资源状态时明确报告需要人工恢复。
        每步失败记入清单、不中断其余步骤、不掩盖原异常；返回失败清单
        （供调用方断言与上报）。恢复配置执行中途失锁（写操作前的
        fencing 再复核失败）抛 _TeardownLockLost，由本函数转为失锁分支。
        allow_config_restore（A10 P0-1 S1）：默认 True；取锁后初始化失败
        时 run_stage_e() 传 False——恢复配置跳过（本 run 未改过配置，无物
        可恢复）、记 config_restore_skipped，不记入 teardown_log。参数可选，
        T104/T113 的无参猴子补丁仍可直接调用原函数；复核用的本 run 身份由
        run_stage_e() 事先写入 self._teardown_run_id / self._teardown_fencing。"""
        errors = []
        self._in_teardown = True
        lost = False
        try:
            for step, fn in (("停实例", self._stop_instance),
                             ("恢复配置", self._restore_config),
                             ("正式库对账", self.check_formal_baseline)):
                if self._teardown_step_hook is not None:
                    try:
                        self._teardown_step_hook(step)
                    except Exception as exc:  # noqa: BLE001
                        errors.append("收尾钩子失败（%s）：%r" % (step, exc))
                if lost:
                    self._teardown_lost_step(step, fn, errors)
                    continue
                if not self._check_teardown_fencing():
                    lost = True
                    if self.teardown_state == "acquired":
                        # A10 P0-1 S2：执行中/收尾中失锁。
                        self.teardown_state = "lost-during-execution"
                    self.teardown_lost_lock = True
                    self.teardown_lock_lost_at = step
                    self._teardown_lost_step(step, fn, errors)
                    continue
                if step == "恢复配置" and not allow_config_restore:
                    # A10 P0-1 S1（取锁后初始化失败）：本 run 未改过配置，
                    # 无物可恢复；跳过写操作并记 skipped，不记入 teardown_log。
                    self.config_restore_skipped = True
                    continue
                try:
                    fn()
                    self.teardown_log.append(step)
                except _TeardownLockLost:
                    lost = True
                    if self.teardown_state == "acquired":
                        # A10 P0-1 S2：执行中/收尾中失锁。
                        self.teardown_state = "lost-during-execution"
                    self.teardown_lost_lock = True
                    self.teardown_lock_lost_at = step + "（执行中）"
                    if step == "恢复配置":
                        self.config_restore_skipped = True
                except Exception as exc:  # noqa: BLE001
                    errors.append("%s失败：%r" % (step, exc))
            if lost:
                errors.append("收尾期间失锁：执行结果不可信，须人工恢复"
                              "（失败即停止）")
        finally:
            self._in_teardown = False
        self.teardown_errors = errors
        return errors

    def run_stage_e(self, mode, d_marker, e_approval, expected, now,
                    e_ops=None):
        """建模 --wal-restore 独立入口（A8 重构，GT 第六轮 P0-1/P0-2/P0-3）。
        A4 改（GT P1-2）：mode 作显式参数，不读任何隐式全局变量。
        A5 改（GT P1）：expected 作显式参数，内部核对一律用收到的
        expected，不再读模块级 E_INSTANCE / E_D_MARKER_VALUE。
        A6 改（GT 第四轮 P0-1）：enforce_trust_root 为 True 时，先验
        信任根（公钥指纹须等于独立登记值）再验签；指纹不符即拒绝，
        拒绝原因须是“指纹”。默认值 False 只为 T01–T60 回归；真实
        脚本无此开关，指纹验证在 load_approval_trust() 内无条件执行。
        A6 改（GT 第四轮 P0-2）：接 claim_store 时，先取独占锁，认领
        在锁内重读后原子写入，写入失败即停止，不带未记录的已用状态
        执行 E。
        A6 改（GT 第四轮 P1-2）：接 watermark_store 时，先从磁盘同步
        水位（缺失/损坏/篡改即拒绝），再在锁内原子推进；无存储时走
        内存水位（A5 旧形态）。
        A7 改（GT 第五轮 P0-1）：锁覆盖整个 E 操作——取锁后，门禁、
        认领、全部 E 操作、安全收尾都在锁内完成；释放是 finally 里的
        最后一步（先停续租线程，再释放；核对 owner_pid + run_id +
        fencing，锁已易主即不动）。A6 缺口（已核实）：旧 run_stage_e
        在 finally 里先释放锁，WAL/备份/恢复/重启全在锁外执行，与
        “锁在整个 E 操作期间保持”的注释不一致；本轮修齐。
        A7 改（GT 第五轮 P0-2）：取锁后立即启动续租线程（LEASE/3
        周期调用 renew_lease），长 E 操作期间租约不断；每步 E 操作
        前复核 fencing（锁已易主或租约过期即停）。
        A8 改（GT 第六轮 P0-1）：成功路径不再绕过安全收尾——执行阶段
        不用 return，结果记入 result 变量；StageRefused 与普通异常都
        记入 error 变量；_safe_teardown() 在执行阶段之后无条件执行一次，
        成功与失败路径都走；收尾失败时无原异常则以收尾失败拒绝，有原
        异常则保留原异常、收尾失败记入 teardown_errors 上报；最后按
        error 决定返回或抛原异常。A7 缺口（已核实）：try 内 return
        “e-executed”/“entered-but-not-executed” 直接返回，else 中的
        _safe_teardown() 永不执行；except 只捕 StageRefused，其他异常
        也不进收尾。
        A8 改（GT 第六轮 P0-2）：取锁、读 fencing、启动续租全部纳入
        同一个外层 try/finally（统一资源管理）；任一步失败都走统一
        finally 清理，不遗留活动锁。A7 缺口（已核实）：acquire →
        _read_lock_fencing → start_renewal 全在 try 之前，初始化失败
        时锁没有经过统一释放流程。
        A8 改（GT 第六轮 P0-3）：finally 里停续租线程后确认真正退出
        （stop_renewal 返回 alive/error）；线程仍存活时不释放锁、不报
        告成功，锁留待人工恢复；线程内异常由主线程检查上报。A7 缺口
        （已核实）：join(timeout=10) 超时返回不代表线程已结束，后续仍
        执行 release_lock；LeaseRenewer.run() 只捕 StageRefused，其他
        异常丢到线程未处理异常打印里，主线程看不到。
        A10 改（GT 第八轮 P0-1）：四态收尾——S0 尚未取得锁时收尾按设计
        跳过（acquire_lock 失败即记状态、跳过 teardown、不执行任何写
        操作；A9 代码里这条路径同样跳过收尾，GT 所述“进入内层 except、
        继续调 _safe_teardown”与 A9 代码实际走向不符，见报告第一节）；
        S1 已取得锁但初始化失败时受限收尾（_safe_teardown 传
        allow_config_restore=False）；S2 执行中/收尾中失锁沿用 A9 规则；
        S3 正常完成但释放锁失败时不得报告成功（A9 只记 flag，本轮改为
        以 StageRefused 拒绝、转人工恢复）。_check_teardown_fencing()
        改 fail-closed（身份缺失即失锁）。
        A8 改（GT 第六轮 P1-1）：WatermarkHistory 接入 E 主流程——提供
        watermark_history 时，执行前加载并全链验证历史与锚点，推进时
        同时验证两个链头；未提供时沿用旧 WatermarkStore（T01–T102
        回归）。A7 缺口（已核实）：新历史链只独立测试（T96–T101），
        run_stage_e() 仍调旧类；修正方案把切换安排到 B 阶段。
        A11 改（GT 第九轮 P1-1）：初始化失败捕获覆盖所有普通 Exception——
        start_renewal() 内 Thread.start() 可能抛 RuntimeError，不再只捕
        StageRefused；任一普通异常都进 S1 受限收尾、保留原始异常。
        A11 改（GT 第九轮 P1-2）：_restore_config() 的 finally 检查
        _mutex_release() 返回值，返回 False 即记 config_mutex_release_failed
        并拒绝、转人工恢复，不得报告正常收尾成功。
        e_ops：模拟 E 操作清单（阶段名或可调用对象），None 时行为与
        A6 一致（只走到入口、返回 "entered-but-not-executed"，不执行
        任何 E 操作——T01–T86 回归用）；给定时在锁内逐项执行，全部
        完成返回 "e-executed"。模拟永不执行真实 WAL/备份/恢复。
        纵深防御：函数首行依次自检——模式、信任根（强制时）、D 通过
        标记六项逐项核对（A4 P1-1 四项 + A5 P0-2 run_id 与基线摘要两
        项）、E 双人签名审批凭证（A5 P0：两份签名分别用基线公钥真实
        验证）、样本绑定（A5 P0-2：用 D 的 marker 重读恢复库样本行，
        与 D 证据比对），任一不满足即拒绝。--wal-restore 参数本身不是
        审批：无 E 审批凭证即拒绝。门全开时先把本凭证记为已用（单次
        使用，防重复使用），再更新时间水位（防时钟回拨）。
        A9 改（GT 第七轮 P0-1）：收尾前先把本 run 身份（run_id +
        fencing）交给 _safe_teardown()，收尾每步之前都做 fencing 复核；
        失锁后停实例（按 PID）与只读对账仍可执行、恢复配置必须停、只读
        对账结论记不可信；收尾错误清单非空时以 StageRefused（须人工恢复）
        拒绝，即使 E 五步已成功——A8 的 T113 取舍（E 已成功仍报告成功、
        仅记 lock_release_failed）已被 GT 明确否决，本轮改写。"""
        self.e_entry_invocations += 1
        if mode != "wal-restore":
            raise StageRefused("E 入口要求 --wal-restore，当前 mode=%r"
                               % (mode,))
        result = None
        error = None
        teardown_errors = []
        lock_acquired = False
        fencing = None
        renewer = None
        renewer_started = False
        renewer_alive = False
        renewer_error = None
        try:
            # ---- 资源获取（外层 try 内；任一步失败都走统一 finally）----
            # A10 P0-1 四态（GT 第八轮）：teardown_state 全程记录，供测试
            # 与上报断言；默认 never-acquired，直到锁真正到手才改。
            self.teardown_state = ("never-acquired"
                                   if self.claim_store is not None
                                   else "no-lock-memory")
            if self.claim_store is not None:
                try:
                    self.claim_store.acquire_lock(expected.run_id)
                except StageRefused as exc:
                    # S0 尚未取得锁：本 run 未启动任何实例、未改任何配置，
                    # 收尾按设计跳过（不是“异常漏掉收尾”——跳过本身就是
                    # 本状态的定义，T139 断言）；error 即原始获取失败。
                    self.teardown_state = "never-acquired"
                    error = exc
                    raise
                lock_acquired = True
                self.teardown_state = "acquired"
                try:
                    fencing = self._read_lock_fencing(expected.run_id)
                    renewer = self.claim_store.start_renewal(expected.run_id)
                    renewer_started = True
                    self.last_renewer = renewer
                except Exception as exc:  # noqa: BLE001
                    # A11 P1-1（GT 第九轮）：初始化失败捕获覆盖所有普通
                    # Exception，不只 StageRefused——start_renewal() 内部
                    # 的 Thread.start() 还可能抛 RuntimeError（如无法创建新
                    # 线程）；任一普通异常都按 S1 处理：记 acquired-init-failed、
                    # 受限收尾、保留原始异常并原样穿出。BaseException
                    # （KeyboardInterrupt/SystemExit）不捕获、不改写。
                    # S1 已取得锁但初始化失败：锁在我们手里，实例未启动、
                    # 配置未修改。受限收尾：停实例（无操作、安全）可执行，
                    # 恢复配置跳过（无物可恢复），正式库只读对账可执行
                    # （结论仅作记录，不改失败定性）。fencing 若未知
                    # （读 fencing 失败），fail-closed 复核自动走失锁分支，
                    # 同样跳过配置写操作。
                    self.teardown_state = "acquired-init-failed"
                    self._teardown_run_id = expected.run_id
                    self._teardown_fencing = fencing
                    teardown_errors = self._safe_teardown(
                        allow_config_restore=False)
                    error = exc
                    raise
            # ---- 执行阶段（不用 return；结果与异常记入变量）----
            try:
                # A8 P1-1：水位历史链优先——执行前加载并全链验证历史与
                # 锚点；未接历史链时沿用旧 WatermarkStore。
                if self.watermark_history is not None:
                    h_head, _a_head = self.watermark_history.load()
                    self.trust.watermark = datetime.fromisoformat(
                        h_head["value_iso"])
                elif self.watermark_store is not None:
                    stored = self.watermark_store.load()
                    self.trust.watermark = datetime.fromisoformat(
                        stored["value_iso"])
                # A6 P0-1：信任根先行（强制时）；指纹不符即拒绝。
                if self.enforce_trust_root:
                    verify_trust_root(self.trust)
                verify_d_marker(d_marker, expected)
                verify_e_approval(e_approval, expected, now, self.trust)
                self._verify_sample_binding(expected.marker)
                # A6 P0-2：锁内原子认领（fresh read + 原子写）；写入失败
                # 即停止，不带未记录的已用状态执行 E。
                if self.claim_store is not None:
                    self.claim_store.claim_approval(
                        e_approval.get("approval_id"), expected.run_id,
                        expected.instance, now)
                self.trust.consumed_ids.add(e_approval.get("approval_id"))
                # A8 P1-1：水位推进（历史链：同时验证两个链头）。
                if self.watermark_history is not None:
                    self.watermark_history.advance(now)
                elif self.watermark_store is not None:
                    self.watermark_store.advance(now)
                elif self.trust.watermark is None or now > self.trust.watermark:
                    self.trust.watermark = now
                if e_ops:
                    # A7 P0-1：E 操作全部在锁内执行；每步前复核 fencing。
                    for op in e_ops:
                        self._run_e_phase(op, expected.run_id, fencing)
                    self._log.info("E 操作已执行（模拟）：%s"
                                   % (", ".join(self.e_op_log),))
                    result = "e-executed"
                else:
                    self._log.info("E 入口已到达（模拟）：门禁全开，但不执行任何 E 操作")
                    result = "entered-but-not-executed"
            except StageRefused as exc:
                error = exc
            except Exception as exc:  # noqa: BLE001
                # A8 P0-1：普通异常同样进入收尾，不静默、不绕过。
                error = exc
            # ---- 安全收尾：成功与失败路径都执行，不用 else、不用 return 绕过 ----
            # A9 P0-1：收尾前先把本 run 身份交给 _safe_teardown()，供每步
            # fencing 复核用（_safe_teardown 本身保持无参签名，T104/T113
            # 的无参猴子补丁仍可直接调用原函数）。
            self._teardown_run_id = expected.run_id
            self._teardown_fencing = fencing
            teardown_errors = self._safe_teardown()
            if teardown_errors and error is None:
                error = StageRefused("E 安全收尾失败：%s"
                                     % ("；".join(teardown_errors),))
        finally:
            # ---- 统一资源清理：停续租线程（确认真正退出）→ 检查线程异常
            # → 释放前复核归属 → 释放锁（最后一步）----
            if renewer is not None and renewer_started:
                renewer_alive, renewer_error = self.claim_store.stop_renewal(
                    renewer)
            if renewer_error is not None and error is None:
                error = StageRefused("续租线程异常：%r" % (renewer_error,))
            if lock_acquired:
                if renewer_alive:
                    # A8 P0-3：续租线程仍存活——不得正常释放锁并报告成功；
                    # 锁留待人工恢复。
                    self.lock_left_unreleased = True
                    if error is None:
                        error = StageRefused(
                            "续租线程未退出：锁未释放，须人工恢复"
                            "（失败即停止）")
                else:
                    released = self.claim_store.release_lock(
                        expected.run_id, fencing)
                    if not released:
                        # 锁已易主或不存在：释放未动别人的锁（T102 的预期
                        # 情形）。A10 P0-1 S3：正常完成但释放锁失败时，不
                        # 得报告成功——无法确认独占已干净结束，转人工恢复；
                        # 已有原异常时保留原异常、只记 flag。
                        self.lock_release_failed = True
                        if error is None:
                            error = StageRefused(
                                "锁释放失败：锁状态不可信，须人工恢复"
                                "（失败即停止）")
        if error is not None:
            raise error
        return result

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


# ---------------------------------------------------------------- A6 P0-1：公钥信任根（GT 第四轮 P0-1）
# A5 缺口（已核实，见技术调查报告第一节）：
# 修正方案 load_approval_trust()（A5 修正方案 L445-471）直接读
# (base / "S23-审批公钥.json") 生成 Ed25519PublicKey，全程没有计算
# SHA-256、没有与任何独立登记值比对；报告里“SHA-256 已登记”只是对基线
# 文件哈希已记入证据清单的陈述，不是运行时的验证步骤。攻击者同时替换
# 公钥文件与审批文件并用自生成私钥签名，验签会通过（自签自验）。
# 模拟代码里根本没有 load_approval_trust()——信任材料以内存对象传入，
# 该缺口在 A5 模拟里从未被建模、从未被测试。
# A6 修法：指纹来自独立受保护基线（与公钥文件不在同一可写目录）；E 入口
# 加载公钥后先验证指纹，再验签；公钥替换须凯哥 + GT 双重批准（轮换记录
# 双签名，见 rotate_trust_root）。
# 攻击者测试密钥（仅模拟内建模攻击用，绝不是真实批准人密钥）：
# 由固定种子派生（可复现），只为让模拟能真实伪造、真实拒绝。
_ATK_TEST_SK = hashlib.sha256(b"s23-a6-test-signing-key-attacker").digest()
_ATK_TEST_PK = _ed25519_publickey(_ATK_TEST_SK)
_ATK_SKS = {"凯哥": (_ATK_TEST_SK, _ATK_TEST_PK),
            "GT": (_ATK_TEST_SK, _ATK_TEST_PK)}
# 轮换测试密钥（仅模拟内建模合法轮换用，绝不是真实批准人密钥）。
_ROT_KAI_SK = hashlib.sha256(b"s23-a6-test-rotation-key-kai").digest()
_ROT_KAI_PK = _ed25519_publickey(_ROT_KAI_SK)
_ROT_GT_SK = hashlib.sha256(b"s23-a6-test-rotation-key-gt").digest()
_ROT_GT_PK = _ed25519_publickey(_ROT_GT_SK)


def _key_fingerprint(pk_bytes):
    """公钥指纹：公钥原始字节的 SHA-256 hex。"""
    return hashlib.sha256(pk_bytes).hexdigest()


def _canonical_fingerprint_file(fingerprints):
    """指纹文件规范字节：固定键序 + 紧凑分隔 + UTF-8。指纹文件以此规范
    字节写入，部署登记摘要即该规范字节的 SHA-256（加载时核对的
    expected_digest 与此一致，不存在“文件摘要”与“集合摘要”两套值）。"""
    return json.dumps(fingerprints, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


class TrustedFingerprints:
    """独立受保护基线中的公钥指纹（A6 P0-1）：
    - fingerprints：{approver: sha256 hex}。
    - baseline_digest：指纹文件本身的 SHA-256（部署登记值，来自批准文本/
      部署记录，不在可写项目目录里）；加载时先核对文件完整性，再读内容。
    """

    def __init__(self, fingerprints, baseline_digest):
        self.fingerprints = dict(fingerprints)
        self.baseline_digest = baseline_digest


def load_trusted_fingerprints(protected_dir, expected_digest):
    """从独立受保护基线加载公钥指纹（A6 P0-1）：
    1. 读指纹文件原始字节，算 SHA-256，与部署登记摘要比对；不符即拒绝
       （指纹文件被换、被改都拦住；摘要本身不在可写目录里——GT 原话：
       “不能把公钥文件与它自己的 SHA-256 清单放在同一个可写目录，
       就认为完成了防篡改。”）。
    2. 解析 {approver: fingerprint_hex}；每项须为 64 位小写 hex。
    3. 两把指纹缺一不可，否则拒绝。
    返回 TrustedFingerprints。"""
    path = os.path.join(protected_dir, "S23-审批公钥指纹.json")
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise StageRefused("公钥指纹基线缺失：%r（失败即停止）" % (exc,))
    digest = hashlib.sha256(raw).hexdigest()
    if digest != expected_digest:
        raise StageRefused("公钥指纹基线完整性不符：指纹文件可能被篡改"
                           "（失败即停止）")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        raise StageRefused("公钥指纹基线无法解析（失败即停止）")
    if not isinstance(data, dict):
        raise StageRefused("公钥指纹基线不是对象（失败即停止）")
    for approver in ("凯哥", "GT"):
        fp = data.get(approver)
        if not isinstance(fp, str) or len(fp) != 64:
            raise StageRefused("公钥指纹缺失或格式不对：%s（失败即停止）"
                               % approver)
        try:
            int(fp, 16)
        except ValueError:
            raise StageRefused("公钥指纹不是 hex：%s（失败即停止）"
                               % approver)
        if fp != fp.lower():
            raise StageRefused("公钥指纹不是小写 hex：%s（失败即停止）"
                               % approver)
    return TrustedFingerprints(data, digest)


def verify_trust_root(trust):
    """E 入口加载公钥后先验证指纹（A6 P0-1），在任何签名验证之前调用：
    - 指纹未登记（trust.fingerprints is None）→ 拒绝（信任根未闭环）。
    - 两把公钥缺一不可；每把公钥原始字节的 SHA-256 须等于登记指纹。
    - 指纹集合的规范摘要须等于加载时登记的基线摘要（防加载后被换）。
    任一不符即拒绝。"""
    if getattr(trust, "fingerprints", None) is None:
        raise StageRefused("公钥指纹未登记：信任根未闭环，拒绝执行 E"
                           "（失败即停止）")
    for approver in ("凯哥", "GT"):
        pk = trust.public_keys.get(approver)
        if pk is None:
            raise StageRefused("审批公钥基线缺少%s的公钥（失败即停止）"
                               % approver)
        fp = trust.fingerprints.get(approver)
        if fp is None:
            raise StageRefused("公钥指纹缺失：%s（失败即停止）" % approver)
        if _key_fingerprint(pk) != fp:
            raise StageRefused("公钥指纹不符：%s 的公钥与登记指纹不一致，"
                               "公钥可能已被替换（失败即停止）" % approver)
    digest = trust.fingerprint_baseline_digest
    if digest is not None:
        actual = hashlib.sha256(
            _canonical_fingerprint_file(trust.fingerprints)).hexdigest()
        if actual != digest:
            raise StageRefused("公钥指纹集合摘要不符：指纹可能被篡改"
                               "（失败即停止）")
    return True


def load_public_keys_file(path):
    """从基线文件加载公钥（hex → bytes）；文件缺失或解析失败即拒绝。
    本函数只读文件、不验证指纹——指纹验证由 verify_trust_root 在
    load_trust_with_fingerprints 内做（加载后先验证，再组装信任对象）。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise StageRefused("公钥基线文件缺失：%r（失败即停止）" % (exc,))
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        raise StageRefused("公钥基线文件无法解析（失败即停止）")
    keys = {}
    for approver in ("凯哥", "GT"):
        hex_key = data.get(approver)
        if not isinstance(hex_key, str):
            raise StageRefused("公钥基线缺少%s的公钥（失败即停止）" % approver)
        try:
            keys[approver] = bytes.fromhex(hex_key)
        except Exception:  # noqa: BLE001
            raise StageRefused("公钥基线%s的公钥不是合法 hex（失败即停止）"
                               % approver)
    return keys


def load_trust_with_fingerprints(public_keys, trusted):
    """用已验证的指纹组装信任材料（A6 P0-1）：先验证指纹，通过后才返回
    ApprovalTrust；指纹不符即拒绝，不返回“半可信”的信任对象。"""
    trust = ApprovalTrust(public_keys,
                          fingerprints=dict(trusted.fingerprints),
                          fingerprint_baseline_digest=trusted.baseline_digest)
    verify_trust_root(trust)
    return trust


def _a6_test_trust(public_keys=None):
    """测试用信任材料（A6）：用测试公钥算指纹，基线摘要即指纹集合的
    规范摘要；模拟“指纹已在独立受保护基线登记”的状态。"""
    keys = dict(public_keys if public_keys is not None else TEST_PUBLIC_KEYS)
    fps = {who: _key_fingerprint(pk) for who, pk in keys.items()}
    digest = hashlib.sha256(_canonical_fingerprint_file(fps)).hexdigest()
    return ApprovalTrust(keys, fingerprints=fps,
                         fingerprint_baseline_digest=digest)


def _rotation_canonical(new_fingerprints, prev_head):
    payload = {"prev_head": prev_head,
               "new_fingerprints": new_fingerprints}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def rotate_trust_root(old_trust, new_public_keys, new_fingerprints,
                      rotation_signatures):
    """公钥轮换（A6 P0-1）：新指纹须经凯哥 + GT 双重批准——轮换记录由
    双方用旧私钥签名（规范载荷绑定旧指纹头 + 新指纹）；任一签名缺失或
    验证失败即拒绝。轮换后旧公钥失效（指纹已换），旧审批一律拒绝。
    返回新 ApprovalTrust（带新指纹）。"""
    if getattr(old_trust, "fingerprints", None) is None:
        raise StageRefused("轮换验证缺少旧指纹登记（失败即停止）")
    prev_head = hashlib.sha256(
        _canonical_fingerprint_file(old_trust.fingerprints)).hexdigest()
    canonical = _rotation_canonical(new_fingerprints, prev_head)
    for approver in ("凯哥", "GT"):
        sig_hex = rotation_signatures.get(approver)
        if not sig_hex:
            raise StageRefused("公钥轮换缺少%s的签名（失败即停止）" % approver)
        pk = old_trust.public_keys.get(approver)
        if pk is None:
            raise StageRefused("轮换验证缺少%s的旧公钥（失败即停止）" % approver)
        try:
            sig = bytes.fromhex(sig_hex)
        except Exception:  # noqa: BLE001
            raise StageRefused("公钥轮换%s的签名不是合法 hex（失败即停止）"
                               % approver)
        if not _ed25519_checkvalid(sig, canonical, pk):
            raise StageRefused("公钥轮换%s的签名验证失败（失败即停止）"
                               % approver)
    for approver in ("凯哥", "GT"):
        pk = new_public_keys.get(approver)
        if pk is None:
            raise StageRefused("轮换后缺少%s的新公钥（失败即停止）" % approver)
        if _key_fingerprint(pk) != new_fingerprints.get(approver):
            raise StageRefused("轮换后新公钥与新指纹不符：%s（失败即停止）"
                               % approver)
    new_digest = hashlib.sha256(
        _canonical_fingerprint_file(new_fingerprints)).hexdigest()
    return ApprovalTrust(new_public_keys,
                         fingerprints=dict(new_fingerprints),
                         fingerprint_baseline_digest=new_digest)


def _signed_approval_with(sks, instance=E_INSTANCE,
                          d_marker=E_D_MARKER_VALUE, run_id=E_RUN_ID,
                          approval_id=E_APPROVAL_ID):
    """用给定私钥映射签发审批（测试用：攻击者密钥、轮换后新密钥）。
    sks：{approver: (sk_bytes, pk_bytes)}。"""
    approval = {"stage": "E", "instance": instance, "d_marker": d_marker,
                "run_id": run_id, "approvers": ["凯哥", "GT"],
                "approved_at": _iso(E_APPROVED_AT),
                "expires_at": _iso(E_EXPIRES_AT),
                "approval_id": approval_id, "signatures": {}}
    for who in ("凯哥", "GT"):
        sk, pk = sks[who]
        canonical = _approval_canonical("E", instance, d_marker, approval_id,
                                        _iso(E_APPROVED_AT),
                                        _iso(E_EXPIRES_AT), who, run_id)
        approval["signatures"][who] = _ed25519_signature(
            canonical, sk, pk).hex()
    return approval


def _attacker_approval(instance=E_INSTANCE, d_marker=E_D_MARKER_VALUE,
                       run_id=E_RUN_ID):
    """攻击者伪造的审批（A6 P0-1 攻击场景）：攻击者用自生成密钥对签名
    （两个槽位同一把攻击者私钥）；配合同样被替换的公钥文件时，若无指纹
    验证，验签会通过——T62/T67 证明指纹检查拦住了它。"""
    return _signed_approval_with(_ATK_SKS, instance=instance,
                                 d_marker=d_marker, run_id=run_id)


# ---------------------------------------------------------------- A6 P0-2：审批单次使用并发安全（GT 第四轮 P0-2）
# A5 缺口（已核实，见技术调查报告第一节）：
# 修正方案 run_stage_e()（A5 修正方案 L254-258）顺序是“查已用 → 内存
# set 记已用 → save_trust() 写回文件”；save_trust()（L469-480）是普通
# write_text（截断写，无锁、无原子改名）；模拟 run_stage_e()
# （s23_stageA5_simulation.py L1176）只在内存 set 里 add。真实 E 是独
# 立进程：T1 进程1读已用记录（没有）→ T2 进程2读（没有）→ T3/T4 两边
# 验签通过 → T5/T6 两边写入已用记录 → T7 两边都可能进入 E。
# A6 修法：独占锁（O_EXCL 锁文件 + 租约）在整个 E 操作期间保持；锁内
# 重新从磁盘读认领记录；验证未用过；临时文件 + os.replace 原子写入认
# 领记录；写入成功才允许继续。进程异常退出、锁遗留、状态恢复见
# DiskClaimStore.recover()；锁与认领的时序一律用真实墙钟（租约），
# 业务时间（审批窗口、水位）仍用调用方传入的 now。
class DiskClaimStore:
    """审批认领的磁盘存储（A6 P0-2 建，A7 重构锁机制，GT 第五轮 P0-1/P0-2）：
    目录结构（测试用临时目录；真实脚本里为 00-审批与基线/ 下的 claims/
    子目录与认领锁文件）：
    - claim.lock：独占锁文件（O_EXCL 创建），内容 {owner_pid, run_id,
      fencing, acquired_at, lease_expires}（ISO +08:00）；fencing 是
      单调递增的接管代次（每次接管旧值 + 1），E 操作每步前凭它复核；
      租约过期不再直接等于“可打破”——只有租约过期且持有进程已死亡
      才是 expired-dead，租约过期但持有进程仍存活是 expired-live，
      任何人不得打破；锁在整个 E 操作期间保持，安全收尾完成后才释放
      （释放是 run_stage_e finally 里的最后一步）。
    - claim.lock.takeover：接管意向文件（O_EXCL 创建），一次只允许
      一个接管者在临界区内，接管过程串行化；崩溃遗留的陈旧意向文件
      （超 30 秒或 owner 已死亡）可清理。
    - claims/<approval_id>.json：认领记录（临时文件 + os.replace 原子
      写入），内容 {approval_id, run_id, instance, claimant_pid,
      claimed_at}；文件存在且合法即“已被认领”。
    - consumed.json：已用记录镜像（A5 兼容审计，锁内更新；授权判断以
      claims/ 文件为准，不读本文件作决定）。
    """

    LOCK_NAME = "claim.lock"
    LEASE_SECONDS = 120
    STALE_GRACE_SECONDS = 10
    TAKEOVER_INTENT_STALE_SECONDS = 30
    RENEW_INTERVAL_DIVISOR = 3
    # A8 P0-4 建、A9 P0-2 重构：续租与接管共用的原子互斥锁文件
    # （O_EXCL 创建）；删除唯一路径是 _mutex_unlink_if_identity
    # （flock 内身份核验后删），见 _mutex_*。
    MUTEX_NAME = "claim.lock.mutex"
    MUTEX_STALE_SECONDS = 10  # 互斥锁持有者已死且文件超此时限才可清理重建
    STOP_TIMEOUT = 10  # A8 P0-3：停续租线程的 join 超时（秒）；测试可调小

    def __init__(self, directory):
        self.directory = directory
        self.claims_dir = os.path.join(directory, "claims")
        os.makedirs(self.claims_dir, exist_ok=True)
        self.lock_path = os.path.join(directory, self.LOCK_NAME)
        self.mutex_path = os.path.join(directory, self.MUTEX_NAME)
        # A14：专用 .tmp 互斥锁路径（claim-tmp.lock，与续租/接管互斥锁
        # 是两个独立文件，互不阻塞；只串行化 claim_approval() 的 .tmp 写
        # 与 recover() 的 _cleanup_stale_tmp_files() 清扫）。
        self.tmp_mutex_path = os.path.join(directory, "claim-tmp.lock")
        self.consumed_path = os.path.join(directory, "consumed.json")
        self.renew_count = 0  # A7：续租线程成功续租次数（供测试断言）
        # A8：续租间隔（秒）。None 时用 LEASE_SECONDS//RENEW_INTERVAL_DIVISOR；
        # 测试可调小以便快速触发续租；真实脚本里该值是部署参数。
        self.renew_interval = None
        # A8：测试钩子（默认 None 即无操作；真实脚本里不存在）。
        # _pre_replace_barrier：续租/接管进入临界区前等待的同步屏障
        #   （threading.Barrier），用于精确制造续租与接管竞争。
        # _renew_write_hook：续租写临时文件后、os.replace 前调用，
        #   用于模拟续租线程卡在文件写入阶段。
        # _intent_cleanup_hook：意向清理删前重读前调用，用于模拟另一进程
        #   在读删之间新建意向。
        self._pre_replace_barrier = None
        self._renew_write_hook = None
        self._intent_cleanup_hook = None
        # A11 P1-1 测试注入（仅测试用）：为真时 start_renewal() 在构造
        # LeaseRenewer 后、调 start() 前抛 RuntimeError，模拟
        # Thread.start() 启动失败（线程未启动）。
        self.fail_start_renewal_runtime = False
        # A11 资源获取边界测试注入（仅测试用）：fail_lock_write_mode 为
        # "write-empty" / "write-partial" / "fsync" 时，acquire_lock()
        # 在相应位置注入 OSError；_acquire_residual_hook 在残留锁清理前
        # 调用，供 T146(d) 模拟他进程替换残留锁。
        self.fail_lock_write_mode = None
        self._acquire_residual_hook = None
        # A12 P1-1 测试注入（仅测试用）：fail_mutex_write_mode 为
        # "write-empty" / "write-partial" / "fsync" 时，_mutex_acquire()
        # 在相应位置注入 OSError；"write-short"（A13）时只写前 10 字节且
        # 不抛异常，模拟静默短写，靠随后长度检查捕获；_mutex_cleanup_hook
        # 在残留互斥锁清理前
        # 调用，供 T150 模拟他进程替换残留互斥锁。
        self.fail_mutex_write_mode = None
        self._mutex_cleanup_hook = None
        # A14 P1/P2 测试注入（仅测试用）：fail_claim_lock_write_mode 为
        # "write-short" 时，acquire_lock() 只写前 10 字节且不抛异常，
        # 模拟静默短写，靠随后长度检查捕获；fail_intent_write_mode 为
        # "write-short" 时，_takeover_lock() 的意向写同样只写前 10 字节。
        self.fail_claim_lock_write_mode = None
        self.fail_intent_write_mode = None
        # A14 .tmp 清扫测试钩子（仅测试用）：_tmp_sweep_hook 在
        # _cleanup_stale_tmp_files() 持锁、重读状态通过后、逐文件删除前
        # 调用，供 T160 精确制造“清扫进行中、另一进程新建认领锁”的竞争。
        self._tmp_sweep_hook = None
        # A12 P1-2 统一释放结果处理：mutex_release_failures 为统一台账
        # （[{context, at}]，按调用点记）；renew_mutex_release_failed /
        # takeover_mutex_release_failed /
        # last_intent_cleanup_release_failed 为各调用点最近一次释放结果
        # （True 表示释放失败），供调用方与测试断言读取。
        self.mutex_release_failures = []
        self.renew_mutex_release_failed = False
        self.takeover_mutex_release_failed = False
        self.last_intent_cleanup_release_failed = False
        # A12 P1-2 测试注入（仅测试用）：fail_mutex_release_contexts 为
        # 调用点 context 集合；_mutex_release_checked() 对集合内的调用点
        # 模拟释放失败（不实际调 _mutex_release，互斥锁文件仍在，与真实
        # 释放失败一致）。context 取值：renew / takeover / intent-cleanup /
        # restore-config。
        self.fail_mutex_release_contexts = set()

    # -- 锁 --
    @staticmethod
    def _holder_alive(pid):
        """持锁进程是否存活（A7，GT 第五轮 P0-2；A8 P1-2 改为唯一入口
        _platform_alive）：只调平台适配器，不直接碰进程 API。
        pid 非法即视为死亡。"""
        return DiskClaimStore._platform_alive(pid)

    @staticmethod
    def _platform_alive(pid):
        """平台存活判定适配器（A8 P1-2）：本模拟的 Linux 实现用信号 0
        探活；Windows 真实脚本须把本函数体换成 OpenProcess 句柄核对
        （见修正方案 Windows 设计节），其余代码只调本函数。本文件内
        唯一的进程探活调用点（T122 核对）。pid 非法即视为死亡。"""
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # 进程存在，只是无权发信号
        except OSError:
            return False
        return True

    def _lock_digest(self):
        """锁文件当前内容的 SHA-256 摘要（A7 接管比对用）；文件不存在
        返回 None。"""
        try:
            with open(self.lock_path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except OSError:
            return None

    def _mutex_unlink_if_identity(self, expected_nonce, expected_pid,
                                  expected_at, mutex_path=None):
        """身份核验删除（A9 P0-2，GT 第七轮）：互斥锁唯一的删除路径。
        打开互斥锁文件 → flock(LOCK_EX) 独占 → fstat 核对 inode 与
        os.stat(path) 的 inode 一致（文件仍挂在该路径下）→ 重读文件内容
        核对 nonce/pid/at 与期望身份逐项一致 → 全部一致才在持 flock
        期间 os.unlink → 返回 True；任一不符返回 False，不动文件。
        flock 的作用域：同一文件系统上所有协作进程（含线程，flock 按
        打开文件描述符区分）都经此函数串行化，删除时刻的身份核对在锁内
        完成，旧读数不能直接删。边界：该机制只约束协作进程（同一份代码
        的实例）；非协作进程直接 unlink 仍可破坏，部署上靠目录 ACL
        （DB-18 权限方案）兜底，不得夸大。"""
        path = mutex_path or self.mutex_path
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return False
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except OSError:
                return False
            try:
                try:
                    st_fd = os.fstat(fd)
                    st_path = os.stat(path)
                except OSError:
                    return False
                if (st_fd.st_ino != st_path.st_ino
                        or st_fd.st_dev != st_path.st_dev):
                    return False
                try:
                    raw = os.read(fd, 1 << 20)
                    holder = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    return False
                if (holder.get("nonce") != expected_nonce
                        or holder.get("owner_pid") != expected_pid
                        or holder.get("at") != expected_at):
                    return False
                try:
                    os.unlink(path)
                except OSError:
                    return False
                return True
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)

    def _mutex_acquire(self, timeout=5.0, mutex_path=None):
        """取得续租/接管共用的原子互斥锁（A8 P0-4 建，A9 P0-2 重构）：
        互斥锁文件用 O_EXCL 创建，创建本身是原子操作；文件内容含
        owner_pid 与随机 nonce。持有者已死且文件超 MUTEX_STALE_SECONDS
        未变时，经身份核验删除路径（_mutex_unlink_if_identity）删掉
        重建（崩溃恢复），绝不按旧读数直接 unlink；否则自旋等待至超时
        即拒绝，不无限等。返回 nonce 令牌。
        临界区只含读锁→核对→写临时文件→os.replace→重读核对等文件操作，
        持有时间短，5 秒超时足够。
        A12 P1-1：写/fsync 失败走 _cleanup_residual_mutex() 身份核实后清理
        （只删本进程本次创建的残留互斥锁），不重试。
        A13 P1-1：os.write() 后立即检查 written == len(payload)；短写
        （written != len(payload)）一律按写入失败处理，抛 OSError 走
        同一 except → _cleanup_residual_mutex() 流程；截断内容无法解析、
        身份无法确认时保留现场、报告人工恢复；绝不返回 token。
        A14 改（GT 第十二轮 P1）：mutex_path 参数——不传即默认互斥锁；传
        tmp 互斥锁路径时同一机制服务于认领 .tmp 串行化（与续租/接管
        互斥锁是两个独立文件，互不阻塞）。"""
        path = mutex_path or self.mutex_path
        deadline = time.monotonic() + timeout
        token = os.urandom(8).hex()
        while True:
            try:
                fd = os.open(path,
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                try:
                    with open(path, "rb") as f:
                        holder = json.loads(f.read().decode("utf-8"))
                    at = datetime.fromisoformat(holder["at"])
                    stale = ((datetime.now(CST) - at).total_seconds()
                             > self.MUTEX_STALE_SECONDS)
                    dead = not self._holder_alive(holder.get("owner_pid"))
                except Exception:  # noqa: BLE001
                    stale, dead = False, False
                if stale and dead:
                    # A9 P0-2：过期回收必须经身份核验删除路径——删除前
                    # 在 flock 内重读核对 nonce/pid/at 与 inode，身份已变
                    # （别人已回收重建）即返回 False，不动文件；随后重读
                    # 再判，不按旧读数删。
                    self._mutex_unlink_if_identity(
                        holder.get("nonce"), holder.get("owner_pid"),
                        holder.get("at"), path)
                    time.sleep(0.01)
                    continue
                if time.monotonic() > deadline:
                    raise StageRefused("互斥锁获取超时：%s 秒内未能进入"
                                       "临界区（失败即停止）" % (timeout,))
                time.sleep(0.01)
                continue
            except OSError as exc:
                raise StageRefused("互斥锁创建失败：%r（失败即停止）"
                                   % (exc,))
            written = 0
            try:
                payload = json.dumps(
                    {"owner_pid": os.getpid(), "nonce": token,
                     "at": _iso(datetime.now(CST))},
                    sort_keys=True).encode("utf-8")
                if self.fail_mutex_write_mode == "write-empty":
                    # A12 测试注入（仅测试用）：写之前即失败，未写入任何字节。
                    raise OSError("模拟互斥锁文件写入失败（未写入任何字节）")
                if self.fail_mutex_write_mode == "write-partial":
                    # A12 测试注入（仅测试用）：只写前 10 字节即失败，残留
                    # 截断内容（无法解析，身份无法确认）。
                    written = os.write(fd, payload[:10])
                    raise OSError("模拟互斥锁文件写入失败（部分写入）")
                if self.fail_mutex_write_mode == "write-short":
                    # A13 测试注入（仅测试用）：只写前 10 字节且不抛异常，
                    # 模拟 os.write() 静默短写；随后长度检查须捕获，不得
                    # 走到 fsync / 返回 token。
                    written = os.write(fd, payload[:10])
                else:
                    written = os.write(fd, payload)
                if written != len(payload):
                    # A13 P1-1：短写一律按写入失败处理——抛 OSError，走
                    # 现有 except OSError → _cleanup_residual_mutex()
                    # 身份核验清理流程；不 fsync、不返回 token。
                    raise OSError(
                        "互斥锁文件短写：实际写入 %d 字节，请求 %d 字节"
                        % (written, len(payload)))
                if self.fail_mutex_write_mode == "fsync":
                    # A12 测试注入（仅测试用）：内容已写全，fsync 失败。
                    raise OSError("模拟互斥锁文件 fsync 失败")
                os.fsync(fd)
            except OSError as exc:
                # A12 P1-1：写/fsync 失败可能留下空互斥锁或部分写入的互斥
                # 锁文件。只允许身份核实后清理本进程创建的残留互斥锁；
                # 无法确认身份时保留现场并报告人工恢复；绝不删他人锁；
                # 不重试（失败即停止，不进入不确定状态）。
                cleaned = self._cleanup_residual_mutex(fd, token, written,
                                                     path)
                if cleaned:
                    raise StageRefused(
                        "互斥锁写入失败：%r；本进程创建的残留互斥锁已清理"
                        "（失败即停止）" % (exc,))
                raise StageRefused(
                    "互斥锁写入失败：%r；残留互斥锁身份无法确认，已保留现场，"
                    "须人工恢复（失败即停止）" % (exc,))
            finally:
                os.close(fd)
            return token

    def _mutex_release(self, token, mutex_path=None):
        """释放互斥锁（A9 P0-2 重构）：先读文件取期望身份（nonce/pid/at），
        再经身份核验删除路径删除；读到的身份只是期望值，删除时刻的身份
        核对在 flock 内重读完成——GT 原文说 release“没有使用文件身份核
        验”，严格讲是“没有在删除时刻做身份核验”（A8 是先读核对、再直接
        unlink，核对依据的是旧读数），本轮改写为准。任一不符返回 False，
        不动别人的锁。返回是否真正释放。"""
        path = mutex_path or self.mutex_path
        try:
            with open(path, "rb") as f:
                holder = json.loads(f.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return False
        if (holder.get("nonce") != token
                or holder.get("owner_pid") != os.getpid()):
            return False
        return self._mutex_unlink_if_identity(
            token, os.getpid(), holder.get("at"), path)

    def _cleanup_residual_mutex(self, fd, token, written,
                              mutex_path=None):
        """清理本进程创建互斥锁文件失败后留下的残留互斥锁（A12 P1-1，
        GT 第十轮）。与 A11 的 _cleanup_residual_lock() 同一设计思路，
        按互斥锁文件内容结构（owner_pid/nonce/at）重写身份核对：
        只允许同时满足两项时删除：
        1. 路径指向的仍是我们刚创建的同一个文件（inode/dev 与 fd 一致，
           即创建后无人换掉该路径）；
        2. 内容身份可确认是本进程本次创建：内容为空且 written==0（创建后
           从未写入，文件即我们创建的空文件），或内容可解析且
           owner_pid 为本进程、nonce 为本次创建的 token（内容已写全，
           仅 fsync 失败）。
        任一不满足即保留现场、返回 False（调用方报告人工恢复）。部分写入
        的截断内容无法解析、身份无法确认，一律保留。测试钩子
        _mutex_cleanup_hook（仅测试用）在身份核对前调用，供 T150 模拟
        另一进程在失败与清理之间替换残留互斥锁。"""
        path = mutex_path or self.mutex_path
        if self._mutex_cleanup_hook is not None:
            try:
                self._mutex_cleanup_hook()
            except Exception:  # noqa: BLE001
                pass
        try:
            st_fd = os.fstat(fd)
            st_path = os.stat(path)
        except OSError:
            return False
        if (st_fd.st_ino != st_path.st_ino
                or st_fd.st_dev != st_path.st_dev):
            return False
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            return False
        if raw == b"" and written == 0:
            pass
        else:
            try:
                holder = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                return False
            if (holder.get("owner_pid") != os.getpid()
                    or holder.get("nonce") != token):
                return False
        try:
            os.unlink(path)
        except OSError:
            return False
        return True

    def _note_mutex_release_failure(self, context):
        """记一笔互斥锁释放失败（A12 P1-2 统一台账）：调用点 context 与
        时间；只记账，不抛错、不删锁。"""
        self.mutex_release_failures.append(
            {"context": context, "at": _iso(datetime.now(CST))})

    def _mutex_release_checked(self, token, context, mutex_path=None):
        """统一互斥锁释放结果处理（A12 P1-2，GT 第十轮）：所有生产调用点
        释放互斥锁只走本函数，不得直接调 _mutex_release() 后丢弃返回值。
        返回是否真正释放；失败时记入统一台账 mutex_release_failures
        （按调用点 context 记），供调用方与审计读取。本函数本身不抛错、
        不删锁、不重试——释放失败的处置（拒绝/转人工恢复）由各调用方按
        自身语义决定，不得掩盖调用方原始异常。测试注入（仅测试用）：
        fail_mutex_release_contexts 含 context 时模拟释放失败（不实际
        调 _mutex_release，互斥锁文件仍在，与真实释放失败一致）。"""
        path = mutex_path or self.mutex_path
        if context in self.fail_mutex_release_contexts:
            self._note_mutex_release_failure(context)
            return False
        try:
            released = self._mutex_release(token, path)
        except Exception:  # noqa: BLE001
            released = False
        if not released:
            self._note_mutex_release_failure(context)
        return released

    def _lock_status(self):
        """返回 (status, owner)：status ∈ absent / live / expired-dead /
        expired-live / empty-stale / unparseable。
        A7 改（GT 第五轮 P0-2）：租约过期不再直接等于“可打破”——只有
        租约过期且持锁进程已死亡才是 expired-dead；租约过期但持有进程
        仍存活是 expired-live，任何人不得打破（fail-closed，等持有者
        自己续租或正常释放）。empty 的判定用真实墙钟与文件 mtime；
        unparseable（非空、解析失败）须人工恢复。"""
        try:
            with open(self.lock_path, "rb") as f:
                raw = f.read()
        except OSError:
            return ("absent", None)
        if not raw:
            mtime = datetime.fromtimestamp(
                os.stat(self.lock_path).st_mtime, tz=CST)
            if (datetime.now(CST) - mtime).total_seconds() > self.STALE_GRACE_SECONDS:
                return ("empty-stale", None)
            return ("live", None)  # 创建中，暂视为占用
        try:
            owner = json.loads(raw.decode("utf-8"))
            lease = datetime.fromisoformat(owner["lease_expires"])
        except Exception:  # noqa: BLE001
            return ("unparseable", None)
        if lease.tzinfo is None:
            return ("unparseable", None)
        if datetime.now(CST) >= lease:
            if self._holder_alive(owner.get("owner_pid")):
                return ("expired-live", owner)
            return ("expired-dead", owner)
        return ("live", owner)

    def acquire_lock(self, run_id):
        """取得独占锁（O_EXCL 创建）。
        A7 改（GT 第五轮 P0-2）：
        - live 锁被占用即拒绝；expired-live（租约过期但持有进程仍存活）
          也拒绝，绝不凭时间 alone 判定持有者死亡；
        - 只有 expired-dead（租约过期且持有进程已死亡）或 empty-stale
          才能接管；接管走 _takeover_lock()：意向文件串行化 + 读锁摘要
          二次确认 + 原子 os.replace 换锁 + 写后重读核对 fencing，任一
          步不符即放弃，绝不凭旧读数 unlink；
        - 新锁记录含 fencing token（单调递增：旧 fencing + 1，无旧锁为
          1），后续每一步 E 操作凭它复核。
        无法解析的锁文件拒绝（须人工恢复，fail-closed）。
        A14 改（GT 第十二轮 P1）：写后检查 written == len(payload)，静默
        短写一律按写入失败处理（抛 OSError 走身份核验清理，不返回 True）。"""
        for _attempt in (1, 2, 3):
            try:
                fd = os.open(self.lock_path,
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                status, owner = self._lock_status()
                if status in ("expired-dead", "empty-stale"):
                    took_over = self._takeover_lock(run_id, status, owner)
                    if self.takeover_mutex_release_failed:
                        # A12 P1-2：接管本身的结果与互斥锁释放失败分开表达——
                        # 接管成功但互斥锁未释放 ≠ 接管失败，也 ≠ 正常成功：
                        # 锁已是本运行的，但互斥保护未干净结束，拒绝并报
                        # 人工恢复，不得返回 True 报告正常成功。
                        raise StageRefused(
                            "接管互斥锁释放失败：接管%s，但互斥保护未正常释放，"
                            "须人工恢复（失败即停止）"
                            % ("成功" if took_over else "失败",))
                    if took_over:
                        return True
                    time.sleep(0.05)
                    continue
                if status == "expired-live":
                    raise StageRefused("认领锁租约过期但持有进程仍存活："
                                       "不得打破，拒绝并发认领（失败即停止）")
                if status == "unparseable":
                    raise StageRefused("认领锁文件无法解析：须人工恢复，"
                                       "拒绝执行（失败即停止）")
                raise StageRefused("认领锁被占用：另一 E 进程正在执行，"
                                   "拒绝并发认领（失败即停止）")
            except OSError as exc:
                raise StageRefused("认领锁创建失败：%r（失败即停止）" % (exc,))
            written = 0
            try:
                now = datetime.now(CST)
                owner = {"owner_pid": os.getpid(), "run_id": run_id,
                         "fencing": 1,
                         "acquired_at": _iso(now),
                         "lease_expires": _iso(
                             now + timedelta(seconds=self.LEASE_SECONDS))}
                payload = json.dumps(owner, sort_keys=True).encode("utf-8")
                if self.fail_lock_write_mode == "write-empty":
                    # A11 测试注入（仅测试用）：写之前即失败，未写入任何字节。
                    raise OSError("模拟锁文件写入失败（未写入任何字节）")
                if self.fail_lock_write_mode == "write-partial":
                    # A11 测试注入（仅测试用）：只写前 10 字节即失败，残留
                    # 截断内容（无法解析，身份无法确认）。
                    written = os.write(fd, payload[:10])
                    raise OSError("模拟锁文件写入失败（部分写入）")
                if self.fail_claim_lock_write_mode == "write-short":
                    # A14 测试注入（仅测试用）：只写前 10 字节且不抛异常，
                    # 模拟 os.write() 静默短写；随后长度检查须捕获，不得
                    # 走到 fsync / 返回 True。
                    written = os.write(fd, payload[:10])
                else:
                    written = os.write(fd, payload)
                if written != len(payload):
                    # A14 P1 认领锁短写（GT 第十二轮）：短写一律按写入失败
                    # 处理——抛 OSError，走现有 except OSError →
                    # _cleanup_residual_lock() 身份核验清理流程；不 fsync、
                    # 不返回 True。
                    raise OSError(
                        "认领锁文件短写：实际写入 %d 字节，请求 %d 字节"
                        % (written, len(payload)))
                if self.fail_lock_write_mode == "fsync":
                    # A11 测试注入（仅测试用）：内容已写全，fsync 失败。
                    raise OSError("模拟锁文件 fsync 失败")
                os.fsync(fd)
            except OSError as exc:
                # A11 资源获取边界（GT 第九轮）：写/fsync 失败可能留下空锁
                # 或部分写入的锁文件。只允许身份核实后清理本进程创建的残留
                # 锁；无法确认身份时保留现场并报告人工恢复；绝不删他人锁。
                cleaned = self._cleanup_residual_lock(fd, run_id, written)
                if cleaned:
                    raise StageRefused(
                        "认领锁写入失败：%r；本进程创建的残留锁已清理"
                        "（失败即停止）" % (exc,))
                raise StageRefused(
                    "认领锁写入失败：%r；残留锁身份无法确认，已保留现场，"
                    "须人工恢复（失败即停止）" % (exc,))
            finally:
                os.close(fd)
            return True
        raise StageRefused("认领锁获取失败：重试后仍被占用（失败即停止）")

    def _cleanup_residual_lock(self, fd, run_id, written):
        """清理本进程创建锁文件失败后留下的残留锁（A11 资源获取边界，
        GT 第九轮）。只允许同时满足两项时删除：
        1. 路径指向的仍是我们刚创建的同一个文件（inode/dev 与 fd 一致，
           即创建后无人换掉该路径）；
        2. 内容身份可确认是本进程本次运行：内容为空且 written==0（创建后
           从未写入，文件即我们创建的空文件），或内容可解析且
           owner_pid/run_id 均为本进程本次运行（内容已写全，仅 fsync 失败）。
        任一不满足即保留现场、返回 False（调用方报告人工恢复）。部分写入
        的截断内容无法解析、身份无法确认，一律保留。测试钩子
        _acquire_residual_hook（仅测试用）在身份核对前调用，供 T146(d)
        模拟另一进程在失败与清理之间替换残留锁。"""
        if self._acquire_residual_hook is not None:
            try:
                self._acquire_residual_hook()
            except Exception:  # noqa: BLE001
                pass
        try:
            st_fd = os.fstat(fd)
            st_path = os.stat(self.lock_path)
        except OSError:
            return False
        if (st_fd.st_ino != st_path.st_ino
                or st_fd.st_dev != st_path.st_dev):
            return False
        try:
            with open(self.lock_path, "rb") as f:
                raw = f.read()
        except OSError:
            return False
        if raw == b"" and written == 0:
            pass
        else:
            try:
                owner = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                return False
            if (owner.get("owner_pid") != os.getpid()
                    or owner.get("run_id") != run_id):
                return False
        try:
            os.unlink(self.lock_path)
        except OSError:
            return False
        return True

    @staticmethod
    def _intent_fingerprint(intent):
        """意向文件身份指纹（A8 P1-1）：owner_pid / run_id / at /
        old_digest 四项；任一不同即不是同一份意向。"""
        if not isinstance(intent, dict):
            return None
        return (intent.get("owner_pid"), intent.get("run_id"),
                intent.get("at"), intent.get("old_digest"))

    def _read_intent(self, intent_path):
        """读意向文件并解析；不存在或解析失败返回 None。"""
        try:
            with open(intent_path, "rb") as f:
                return json.loads(f.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def _intent_is_stale(self, intent_path, intent):
        """判断一份意向是否陈旧（A7 规则原样保留）：超
        TAKEOVER_INTENT_STALE_SECONDS 未完成，或其 owner 进程已死亡，
        即视为接管者已崩溃；解析失败的残留须超过 5 秒未变才删——写意向
        是同步单次写，5 秒足够完成，不误删正在写的意向。"""
        try:
            at = datetime.fromisoformat(intent["at"])
            if at.tzinfo is not None:
                if ((datetime.now(CST) - at).total_seconds()
                        > self.TAKEOVER_INTENT_STALE_SECONDS):
                    return True
            return not self._holder_alive(intent.get("owner_pid"))
        except Exception:  # noqa: BLE001
            try:
                age = time.time() - os.stat(intent_path).st_mtime
            except OSError:
                return False
            return age > 5

    def _cleanup_stale_intent_locked(self):
        """清理崩溃遗留的接管意向文件（内部版，调用方须已持互斥锁）：
        读意向→判陈旧→（测试钩子）→删前重读核对身份→改名到唯一垃圾名
        再删垃圾名。指纹不符即已有他人新建，放弃；绝不直接 unlink
        意向路径本身（A8 P1-1：读删之间无身份核对会删掉他人新建的意向）。
        无法解析的残留沿用 A7 的 5 秒规则，同样经改名再删。"""
        intent_path = self.lock_path + ".takeover"
        first = self._read_intent(intent_path)
        if first is None:
            try:
                age = time.time() - os.stat(intent_path).st_mtime
            except OSError:
                return
            if age <= 5:
                return
            trash = (intent_path + ".trash.%d.%s"
                     % (os.getpid(), os.urandom(4).hex()))
            try:
                os.replace(intent_path, trash)
            except OSError:
                return
            try:
                os.unlink(trash)
            except OSError:
                pass
            return
        if not self._intent_is_stale(intent_path, first):
            return
        # 测试钩子（仅测试用）：在删前重读之前插入，模拟另一进程新建意向。
        if self._intent_cleanup_hook is not None:
            self._intent_cleanup_hook()
        # 删前重读核对身份：指纹须与首次读取一致，否则已有他人新建，放弃。
        second = self._read_intent(intent_path)
        if (second is None
                or self._intent_fingerprint(second)
                != self._intent_fingerprint(first)):
            return
        # 原子接管式删除：改名到唯一垃圾名再删垃圾名——删的是改名后的旧
        # 文件，绝不直接 unlink 意向路径本身。
        trash = (intent_path + ".trash.%d.%s"
                 % (os.getpid(), os.urandom(4).hex()))
        try:
            os.replace(intent_path, trash)
        except OSError:
            return
        try:
            os.unlink(trash)
        except OSError:
            pass

    def _cleanup_stale_intent(self):
        """清理崩溃遗留的接管意向文件（公开版）：取互斥锁后调内部版。
        互斥锁保证清理与接管/续租的临界区不交错。
        A12 P1-2：返回 {"acquired": bool, "mutex_release_failed": bool}；
        释放失败记入统一台账与 last_intent_cleanup_release_failed，
        调用方 recover() 将其记入动作清单，不得静默。互斥锁获取失败
        （StageRefused）仍返回 acquired False——清理未执行，不报告
        释放失败。"""
        self.last_intent_cleanup_release_failed = False
        try:
            token = self._mutex_acquire()
        except StageRefused:
            return {"acquired": False, "mutex_release_failed": False}
        try:
            self._cleanup_stale_intent_locked()
        finally:
            released = self._mutex_release_checked(token, "intent-cleanup")
            self.last_intent_cleanup_release_failed = not released
        return {"acquired": True,
                "mutex_release_failed": self.last_intent_cleanup_release_failed}

    def _takeover_lock(self, run_id, status, owner):
        """原子接管过期死锁（A8，GT 第六轮 P0-4 重构）：
        与续租共用同一互斥锁（_mutex_acquire/release）：读摘要→建意向→
        二次确认→写临时文件→os.replace→写后核对，整个临界区在互斥锁内
        串行化；续租线程不可能在核对与替换之间换锁。两个关键时刻（续租
        与接管各自进入临界区前）可用 _pre_replace_barrier 同步（测试用，
        精确制造竞争，不靠随机多进程碰运气）。
        意向文件仍保留：一次只允许一个接管者进入本函数体，且是崩溃标记；
        清理与删除都经身份核对（A8 P1-1），不再凭旧读数 unlink。
        A14 改（GT 第十二轮 P2）：意向写后检查写入长度，短写按失败处理
        并按 inode 核对删除自建意向残留，不走到二次确认 / 换锁。
        新 fencing = 旧 fencing + 1（旧锁无 fencing 记为 0）；
        empty-stale 无旧记录时 fencing 从 1 起。"""
        # A12 P1-2：本次接管的释放结果标志先复位（单次调用独立断言）；
        # 释放失败时由 finally 置真，调用方 acquire_lock() 核对。
        self.takeover_mutex_release_failed = False
        old_digest = self._lock_digest()
        if old_digest is None:
            return False
        # 关键时刻同步（测试用）：与续租线程在进入临界区前会合。
        if self._pre_replace_barrier is not None:
            try:
                self._pre_replace_barrier.wait(timeout=10)
            except Exception:  # noqa: BLE001
                return False
        try:
            mutex_token = self._mutex_acquire()
        except StageRefused:
            return False
        intent_path = self.lock_path + ".takeover"
        old_fencing = 0
        if isinstance(owner, dict):
            try:
                old_fencing = int(owner.get("fencing", 0))
            except (TypeError, ValueError):
                old_fencing = 0
        new_fencing = old_fencing + 1
        intent = {"old_digest": old_digest, "owner_pid": os.getpid(),
                  "run_id": run_id, "fencing": new_fencing,
                  "at": _iso(datetime.now(CST))}
        own_fp = self._intent_fingerprint(intent)
        try:
            # 互斥锁内清理陈旧意向（本函数已持锁，调内部版，不重入互斥锁）。
            self._cleanup_stale_intent_locked()
            try:
                fd = os.open(intent_path,
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                return False  # 已有另一接管者在进行
            except OSError:
                return False
            try:
                intent_payload = json.dumps(intent, sort_keys=True).encode("utf-8")
                if self.fail_intent_write_mode == "write-short":
                    # A14 测试注入（仅测试用）：只写前 10 字节且不抛异常，
                    # 模拟 os.write() 静默短写；随后长度检查须捕获，不得
                    # 走到 fsync / 二次确认。
                    intent_written = os.write(fd, intent_payload[:10])
                else:
                    intent_written = os.write(fd, intent_payload)
                if intent_written != len(intent_payload):
                    # A14 P2 接管意向短写（GT 第十二轮）：短写按失败处理——
                    # 关 fd 后删除自建意向残留并返回 False，不走到二次确认
                    # / 换锁。截断意向内容无法解析、指纹核对不到它，必须用
                    # O_EXCL 创建时的 inode 核对后直接删除（首轮模拟证实：
                    # 指纹 helper 对截断文件是空操作，残留会堵住后续接管）。
                    try:
                        st_fd = os.fstat(fd)
                    except OSError:
                        st_fd = None
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    if st_fd is not None:
                        try:
                            st_path = os.stat(intent_path)
                        except OSError:
                            st_path = None
                        if (st_path is not None
                                and st_fd.st_ino == st_path.st_ino
                                and st_fd.st_dev == st_path.st_dev):
                            try:
                                os.unlink(intent_path)
                            except OSError:
                                pass
                    return False
                os.fsync(fd)
            finally:
                try:
                    os.close(fd)
                except OSError:
                    pass
            # 持意向期间二次确认：锁内容须仍是接管前读到的那一份。
            if self._lock_digest() != old_digest:
                return False
            status2, _owner2 = self._lock_status()
            if status2 != status:
                return False
            now = datetime.now(CST)
            owner_new = {"owner_pid": os.getpid(), "run_id": run_id,
                         "fencing": new_fencing,
                         "acquired_at": _iso(now),
                         "lease_expires": _iso(
                             now + timedelta(seconds=self.LEASE_SECONDS))}
            tmp_path = (self.lock_path + ".new.%d.%s"
                        % (os.getpid(), run_id))
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(owner_new, sort_keys=True))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.lock_path)
            # 写后重读核对：只有内容与我一致才算接管成功。
            try:
                with open(self.lock_path, "rb") as f:
                    current = json.loads(f.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                return False
            if (current.get("owner_pid") != os.getpid()
                    or current.get("run_id") != run_id
                    or current.get("fencing") != new_fencing):
                return False
            return True
        finally:
            # A12 P1-2：释放走统一机制；失败记入统一台账与
            # takeover_mutex_release_failed（调用方核对），不抛错、不掩盖
            # 接管本身的返回结果；接管成功与释放失败分开表达。
            released = self._mutex_release_checked(mutex_token, "takeover")
            self.takeover_mutex_release_failed = not released
            # 删意向文件前核对身份：只删本进程创建的那一份。
            try:
                cur = self._read_intent(intent_path)
                if (cur is not None
                        and self._intent_fingerprint(cur) == own_fp):
                    os.unlink(intent_path)
            except OSError:
                pass

    def release_lock(self, run_id, fencing=None):
        """释放锁（A7，GT 第五轮 P0-2）：
        仅当锁文件当前内容同时满足 owner_pid == 本进程、run_id 一致、
        fencing 一致（传入时）才删除；任一不符即不动（不删别人的锁）。
        A6 缺口（已核实）：旧 release_lock 只核对 run_id，不核对
        owner_pid；修正方案声称“仅锁的持有者（owner_pid 与 run_id
        一致）可释放”，代码与注释不一致，A7 修齐。
        删除前用 open+fstat 与 os.stat 比对 inode，防止读到删之间锁
        已被接管换新。返回是否真正释放。"""
        try:
            fd = os.open(self.lock_path, os.O_RDONLY)
        except OSError:
            return False
        try:
            raw = os.read(fd, 1 << 20)
            try:
                owner = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                return False
            if (owner.get("run_id") != run_id
                    or owner.get("owner_pid") != os.getpid()):
                return False
            if fencing is not None and owner.get("fencing") != fencing:
                return False
            try:
                st_fd = os.fstat(fd)
                st_path = os.stat(self.lock_path)
            except OSError:
                return False
            if (st_fd.st_ino != st_path.st_ino
                    or st_fd.st_dev != st_path.st_dev):
                return False  # 路径已指向另一把锁，不动
            try:
                os.unlink(self.lock_path)
            except OSError:
                return False
            return True
        finally:
            os.close(fd)

    def _assert_fencing(self, run_id, fencing):
        """E 操作每步前复核（A7 P0-1/P0-2）：锁文件当前内容须仍是本运行
        的 fencing（owner_pid / run_id / fencing 一致），且租约未过期；
        任一不符即本运行已失锁，立即停止——旧进程不能在失去锁后继续
        执行 E。"""
        try:
            with open(self.lock_path, "rb") as f:
                owner = json.loads(f.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise StageRefused("fencing 复核失败：锁无法读取（%r）"
                               "（失败即停止）" % (exc,))
        if (owner.get("run_id") != run_id
                or owner.get("owner_pid") != os.getpid()
                or owner.get("fencing") != fencing):
            raise StageRefused("fencing 已失效：锁已被他人接管，"
                               "本运行立即停止（失败即停止）")
        try:
            lease = datetime.fromisoformat(owner["lease_expires"])
        except Exception:  # noqa: BLE001
            raise StageRefused("fencing 复核失败：租约无法解析"
                               "（失败即停止）")
        if lease.tzinfo is None or datetime.now(CST) >= lease:
            raise StageRefused("fencing 已失效：租约已过期，"
                               "本运行立即停止（失败即停止）")

    def renew_lease(self, run_id):
        """续租（A8，GT 第六轮 P0-4 重构）：与接管共用同一互斥锁——读锁→
        核对 owner→写临时文件→os.replace→重读核对，整个临界区在互斥锁内
        串行化；接管进程不可能在核对与替换之间换锁。续租前后都验证
        fencing：替换前核对 owner/fencing，替换后重读核对 renew_nonce +
        fencing + owner；任一不符即拒绝，绝不覆盖他人的锁。返回续租后的
        fencing。写盘失败仍按旧契约报 StageRefused。
        A12 P1-2：释放失败不得报告续租成功——续租数据已写入时仍以
        StageRefused 拒绝并在消息中写明 fencing 与人工恢复；原始续租异常
        优先，释放失败只记统一台账。"""
        # 关键时刻同步（测试用）：与接管线程在进入临界区前会合。
        if self._pre_replace_barrier is not None:
            try:
                self._pre_replace_barrier.wait(timeout=10)
            except Exception:  # noqa: BLE001
                raise StageRefused("续租进入临界区前同步失败（失败即停止）")
        # A12 P1-2：本次续租的释放结果标志先复位（单次调用独立断言）。
        self.renew_mutex_release_failed = False
        try:
            mutex_token = self._mutex_acquire()
        except StageRefused:
            raise
        fencing_result = None
        renew_exc = None
        try:
            try:
                with open(self.lock_path, "rb") as f:
                    raw = f.read()
                owner = json.loads(raw.decode("utf-8"))
            except Exception:  # noqa: BLE001
                raise StageRefused("续租失败：认领锁无法读取（失败即停止）")
            if (owner.get("run_id") != run_id
                    or owner.get("owner_pid") != os.getpid()):
                raise StageRefused("续租失败：锁不属于本运行（失败即停止）")
            fencing = owner.get("fencing")
            nonce = os.urandom(8).hex()
            owner["lease_expires"] = _iso(
                datetime.now(CST) + timedelta(seconds=self.LEASE_SECONDS))
            owner["renew_nonce"] = nonce
            tmp_path = (self.lock_path + ".renew.%d.%s"
                        % (os.getpid(), run_id))
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(owner, sort_keys=True))
                    f.flush()
                    os.fsync(f.fileno())
                # 测试钩子（仅测试用）：模拟续租线程卡在文件写入阶段。
                if self._renew_write_hook is not None:
                    self._renew_write_hook()
                os.replace(tmp_path, self.lock_path)
            except OSError as exc:
                raise StageRefused("续租写入失败：%r（失败即停止）" % (exc,))
            try:
                with open(self.lock_path, "rb") as f:
                    current = json.loads(f.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                raise StageRefused("续租后重读失败：锁状态不可信"
                                   "（失败即停止）")
            if (current.get("renew_nonce") != nonce
                    or current.get("fencing") != fencing
                    or current.get("run_id") != run_id
                    or current.get("owner_pid") != os.getpid()):
                raise StageRefused("续租后锁已被他人改写：本次续租作废"
                                   "（失败即停止）")
            fencing_result = fencing
        except BaseException as exc:  # noqa: BLE001
            renew_exc = exc
        finally:
            # A12 P1-2：释放走统一机制；失败记入统一台账与
            # renew_mutex_release_failed（调用方核对），不抛错。
            released = self._mutex_release_checked(mutex_token, "renew")
            self.renew_mutex_release_failed = not released
        if renew_exc is not None:
            # 原始续租异常优先：释放失败只记统一台账供审计，不得掩盖它。
            raise renew_exc
        if not released:
            # A12 P1-2：续租数据已写入（fencing 已更新），但互斥锁实际
            # 未释放——不得返回 fencing 报告续租正常成功；拒绝并报人工恢复。
            raise StageRefused(
                "续租成功但互斥锁释放失败：续租数据已写入（fencing=%r），"
                "互斥保护未正常释放，须人工恢复（失败即停止）"
                % (fencing_result,))
        return fencing_result

    def start_renewal(self, run_id, interval=None):
        """启动租约续租线程（A8）：持有锁期间每 interval 调用一次
        renew_lease()；interval 未给时用 store.renew_interval（测试可调
        小），再未给时用 LEASE_SECONDS//3。续租失败即记错停表，由主流程
        在下一 fencing 复核点发现并停止。返回续租线程对象，释放锁前须显
        式 stop_renewal()。"""
        if interval is None:
            interval = self.renew_interval
        renewer = LeaseRenewer(self, run_id, interval=interval)
        if self.fail_start_renewal_runtime:
            # A11 P1-1 测试注入（仅测试用）：模拟 Thread.start() 抛
            # RuntimeError（线程未启动，与真实启动失败的观测一致）。
            raise RuntimeError("模拟续租线程启动失败：can't start new thread")
        renewer.start()
        return renewer

    def stop_renewal(self, renewer):
        """停止续租线程（A8，GT 第六轮 P0-3）：置停表位并等待线程真正
        退出；返回 (alive, error)：alive 为 True 表示线程在超时后仍存活
        （调用方不得正常释放锁并报告成功）；error 为续租线程内捕获的
        异常（StageRefused 或其他），主线程须检查上报。
        renewer 为 None 时返回 (False, None)。"""
        if renewer is None:
            return (False, None)
        renewer.stop()
        renewer.join(timeout=self.STOP_TIMEOUT)
        return (renewer.is_alive(), getattr(renewer, "error", None))

    # -- 认领 --
    def _claim_path(self, approval_id):
        return os.path.join(self.claims_dir, approval_id + ".json")

    def _assert_lock_held(self, run_id):
        """核对本进程本次运行持有锁（锁文件 owner 的 pid 与 run_id 须
        一致）；未持锁不得认领。"""
        try:
            with open(self.lock_path, "rb") as f:
                owner = json.loads(f.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise StageRefused("认领失败：未持有认领锁（失败即停止）")
        if owner.get("run_id") != run_id or owner.get("owner_pid") != os.getpid():
            raise StageRefused("认领失败：锁不属于本运行（失败即停止）")
        return True

    def read_claim(self, approval_id):
        """锁内重新从磁盘读认领记录（fresh read）：不存在返回 None；
        存在但解析失败或字段缺失即拒绝（fail-closed：认领状态不可信）。"""
        path = self._claim_path(approval_id)
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError:
            return None
        try:
            record = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise StageRefused("认领记录无法解析：%s（失败即停止）" % approval_id)
        for field in ("approval_id", "run_id", "instance", "claimant_pid",
                      "claimed_at"):
            if field not in record:
                raise StageRefused("认领记录字段缺失：%s 缺 %s（失败即停止）"
                                   % (approval_id, field))
        if record["approval_id"] != approval_id:
            raise StageRefused("认领记录 approval_id 不符（失败即停止）")
        return record

    def claim_approval(self, approval_id, run_id, instance, now):
        """在锁内原子认领（调用方须已持有锁）：
        1. 核对锁归属；2. 锁内重新从磁盘读认领记录：已存在合法认领 →
           拒绝；3. 临时文件写认领记录 + fsync + os.replace 原子落盘；
        4. 锁内更新 consumed.json 镜像（临时文件 + os.replace）。
        A14 改（GT 第十二轮 P1）：.tmp 写 + fsync + replace 全程在专用 .tmp
        互斥锁内串行化（与 recover() 的 _cleanup_stale_tmp_files() 互斥；
        续租/接管不碰这把锁，卡住的续租线程不会堵住认领）；
        释放失败时认领记录已落盘即视为已用、不可撤销，报人工恢复。
        任一步失败即拒绝；认领记录一旦落盘，审批即视为已用（即使随后
        E 执行崩溃，也不再允许二次认领，须双批准重发新审批）。"""
        self._assert_lock_held(run_id)
        existing = self.read_claim(approval_id)
        if existing is not None:
            raise StageRefused("审批已被认领：%s（失败即停止）" % approval_id)
        record = {"approval_id": approval_id, "run_id": run_id,
                  "instance": instance, "claimant_pid": os.getpid(),
                  "claimed_at": _iso(now)}
        tmp_path = os.path.join(self.claims_dir, approval_id + ".tmp")
        target = self._claim_path(approval_id)
        # A14 P1 .tmp 并发安全（GT 第十二轮）：.tmp 写 + fsync +
        # os.replace 全程在专用 .tmp 互斥锁内串行化，与 recover() 的
        # _cleanup_stale_tmp_files() 互斥——清扫进行时认领写不到一半被删，
        # 认领写进行时清扫看不到半成品 .tmp；释放失败不掩盖已落盘事实：
        # 认领记录一旦落盘即已用、不可撤销，须报人工恢复。专用锁与续租/
        # 接管互斥锁是两个独立文件：卡住的续租线程不堵认领（T112 保留）。
        replaced = False
        mutex_token = self._mutex_acquire(
            mutex_path=self.tmp_mutex_path)
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(record, sort_keys=True,
                                   ensure_ascii=False))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, target)
            replaced = True
        except OSError as exc:
            raise StageRefused("认领记录写入失败：%r（失败即停止）" % (exc,))
        finally:
            released = self._mutex_release_checked(
                mutex_token, "claim-approval",
                mutex_path=self.tmp_mutex_path)
            if not released:
                if replaced:
                    raise StageRefused(
                        "认领记录已落盘但互斥锁释放失败：审批 %s 已认领、"
                        "不可撤销，须人工恢复（失败即停止）" % approval_id)
                raise StageRefused(
                    "认领记录写入失败且互斥锁释放失败：审批 %s 未认领，"
                    "互斥锁现场须人工恢复（失败即停止）" % approval_id)
        self._update_consumed_mirror(approval_id)
        return record

    def _update_consumed_mirror(self, approval_id):
        """锁内更新 consumed.json 镜像（A5 兼容审计；授权判断不读它）。
        镜像写失败不撤销认领（认领记录已落盘为准），但须抛错告警——
        调用方（run_stage_e）将其视为失败即停止，不带未记账的已用状态
        执行 E。"""
        try:
            try:
                with open(self.consumed_path, "rb") as f:
                    consumed = json.loads(f.read().decode("utf-8"))
                if not isinstance(consumed, list):
                    consumed = []
            except OSError:
                consumed = []
            if approval_id not in consumed:
                consumed.append(approval_id)
            tmp_path = self.consumed_path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(sorted(consumed), ensure_ascii=False))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.consumed_path)
        except OSError as exc:
            raise StageRefused("已用记录镜像写入失败：%r（失败即停止）"
                               % (exc,))

    def recover(self):
        """崩溃恢复（A7，GT 第五轮 P0-2）：
        - 只打破 expired-dead（租约过期且持有进程已死亡）或 empty-stale
          的锁；expired-live（租约过期但持有进程仍存活）不动并上报
          live-expired-lock-kept，绝不凭时间 alone 判定持有者死亡。
        - 打破前用接管意向文件串行化（与 _takeover_lock 同一意向文件）：
          持意向期间二次确认状态未变才 unlink，防止删掉别人刚建的新锁；
          意向被占即放弃打破（fail-closed，下次恢复再处理）。
        - .tmp 清理收进 _cleanup_stale_tmp_files()（A14，GT 第十二轮 P1）：
          持共享互斥锁、持锁后立即重读认领锁状态，live/expired-live/
          unparseable 一律跳过，逐文件改名到唯一垃圾名再删；年龄不作
          安全条件。recover() 本函数体不再直接删任何 .tmp。
        - 意向清理的互斥锁释放失败记入动作清单（A12 P1-2），不得静默。
        - 不删除任何合法认领记录（已认领的审批保持已用）。
        - A13 P1-2 安全门：只有 _cleanup_stale_intent() 返回
          acquired=True 且 mutex_release_failed=False，才允许继续后续
          恢复；任一不满足即立即停止恢复，不得创建接管意向、不得删除
          claim.lock、不得清理 .tmp（全部留待下次成功取得互斥锁后的恢复
          处理），动作清单记拒绝标记并明确人工恢复；原有恢复动作不得被
          错误标记为成功。
        - A14 P1 .tmp 并发安全（GT 第十二轮）：live/expired-live 锁下
          recover() 不得执行 .tmp 清理；absent 状态的 .tmp 清扫须持
          互斥锁且持锁后重读状态；清扫与 claim_approval() 的 .tmp 写
          由同一专用 .tmp 互斥锁串行化。
        返回清理动作清单（供测试断言）。"""
        actions = []
        status, _owner = self._lock_status()
        if status in ("expired-dead", "empty-stale"):
            cleanup_result = self._cleanup_stale_intent()
            if not cleanup_result.get("acquired"):
                # A13 P1-2 安全门（GT 第十一轮）：互斥锁未取得——另一进程
                # 可能正持有互斥锁并在临界区内；立即停止恢复，不得创建
                # 接管意向、不得删除 claim.lock、不得清理 .tmp；保留原始
                # claim.lock、意向文件及互斥锁现场，明确人工恢复。
                actions.append("recover-refused-mutex-not-acquired")
                return actions
            if cleanup_result.get("mutex_release_failed"):
                # A13 P1-2 安全门（GT 第十一轮）：互斥锁释放失败——互斥锁
                # 文件可能已被其他进程替换、当前进程可能已不再拥有该互斥
                # 锁、另一进程可能已进入临界区；立即停止恢复，不得删除
                # claim.lock；释放失败本身仍记入动作清单，不得静默。
                actions.append("intent-cleanup-mutex-release-failed")
                actions.append("recover-refused-mutex-release-failed")
                return actions
            intent_path = self.lock_path + ".takeover"
            try:
                fd = os.open(intent_path,
                             os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
                try:
                    status2, _owner2 = self._lock_status()
                    if status2 == status and self._lock_digest() is not None:
                        try:
                            os.unlink(self.lock_path)
                            actions.append("broke-expired-lock")
                        except OSError:
                            actions.append("break-expired-lock-failed")
                    else:
                        actions.append("break-skipped-lock-changed")
                finally:
                    try:
                        os.unlink(intent_path)
                    except OSError:
                        pass
            except FileExistsError:
                actions.append("break-skipped-intent-busy")
            except OSError:
                actions.append("break-expired-lock-failed")
        elif status == "expired-live":
            actions.append("live-expired-lock-kept")
            actions.append("tmp-cleanup-skipped-live-lock")
            return actions
        else:
            # live / unparseable：锁仍有效、或状态不明——一律不碰 .tmp；
            # absent：无锁可断言，.tmp 清扫只在确认“无锁”且持互斥锁的
            # 前提下由 _cleanup_stale_tmp_files() 处理，不在本函数体直接删。
            if status == "absent":
                actions.extend(self._cleanup_stale_tmp_files())
            else:
                actions.append("tmp-cleanup-skipped-live-lock")
            return actions
        actions.extend(self._cleanup_stale_tmp_files())
        return actions

    def _cleanup_stale_tmp_files(self):
        """清理 claims/ 下的 *.tmp 残留（A14，GT 第十二轮 P1）：
        只允许在同时满足两项时删除：
        1. 本进程已取得专用 .tmp 互斥锁（只与 claim_approval() 的 .tmp 写 +
           fsync + replace、以及其他恢复进程的清扫互斥；续租/接管/意向清理
           不碰这把锁）；
        2. 持锁后立即重读认领锁状态，状态为 absent，或打破成功后的
           expired-dead / empty-stale；live、expired-live、unparseable
           一律跳过（活动锁持有者可能正在写 .tmp；unparseable 状态不明，
           fail-closed）。
        年龄（mtime 新旧）不作安全条件：崩溃残留 .tmp 本身就是秒级新
        文件（T75），旧文件也可能是正在写入的 .tmp。
        逐文件改名到唯一垃圾名再删，避免删到其他进程在改名瞬间新建
        的同名 .tmp；改名失败（文件已被他人删/改）即跳过该文件。
        返回动作清单（供 recover() 并入）。"""
        actions = []
        try:
            mutex_token = self._mutex_acquire(
                mutex_path=self.tmp_mutex_path)
        except StageRefused:
            actions.append("tmp-cleanup-skipped-mutex-busy")
            return actions
        try:
            status, _owner = self._lock_status()
            if status in ("live", "expired-live", "unparseable"):
                actions.append("tmp-cleanup-skipped-live-lock")
                return actions
            if self._tmp_sweep_hook is not None:
                self._tmp_sweep_hook()
            for name in sorted(os.listdir(self.claims_dir)):
                if not name.endswith(".tmp"):
                    continue
                src = os.path.join(self.claims_dir, name)
                junk = os.path.join(
                    self.claims_dir,
                    ".sweep-junk-%d-%s" % (os.getpid(), name))
                try:
                    os.replace(src, junk)
                except OSError:
                    actions.append("remove-tmp-skipped:%s" % name)
                    continue
                try:
                    os.unlink(junk)
                    actions.append("removed-tmp:%s" % name)
                except OSError:
                    actions.append("remove-tmp-failed:%s" % name)
            return actions
        finally:
            released = self._mutex_release_checked(
                mutex_token, "tmp-cleanup",
                mutex_path=self.tmp_mutex_path)
            if not released:
                actions.append("tmp-cleanup-mutex-release-failed")


class LeaseRenewer(threading.Thread):
    """租约续租线程（A7，GT 第五轮 P0-2）：持有锁期间每
    LEASE_SECONDS//3 调用一次 renew_lease()；续租失败即记下错误并
    停表，由主流程在下一 fencing 复核点发现并停止。daemon 线程，
    须由持有者在释放锁前显式 stop_renewal()。每次成功续租记
    store.renew_count + 1（供测试断言续租真实发生）。"""

    def __init__(self, store, run_id, interval=None):
        super().__init__(daemon=True)
        self.store = store
        self.run_id = run_id
        self.interval = interval or max(
            1, store.LEASE_SECONDS // store.RENEW_INTERVAL_DIVISOR)
        # 注意：属性名不得用 _stop——threading.Thread 内部的 _stop()
        # 方法在 join() 时会被调用，同名属性会覆盖它导致 join 报错
        # （TypeError: 'Event' object is not callable）。
        self._stop_event = threading.Event()
        self.error = None

    def run(self):
        while not self._stop_event.wait(self.interval):
            try:
                self.store.renew_lease(self.run_id)
                self.store.renew_count += 1
            except BaseException as exc:  # noqa: BLE001
                # A8 P0-3：任何异常（StageRefused 或其他，如磁盘 OSError）
                # 都记下来，由 E 主线程在 stop_renewal 后检查上报；线程
                # 本身不再把异常丢到 threading 的未处理异常打印里。
                self.error = exc
                return

    def stop(self):
        self._stop_event.set()


# ---------------------------------------------------------------- A7 P0-2：SQLite 原子认领存储
# GT 第五轮建议“重新评估 Windows 原生互斥锁或 SQLite 原子事务方案，
# 不要只依赖普通 JSON 锁文件”。本类建模 SQLite 方案：认领与已用镜像
# 在同一个 BEGIN IMMEDIATE 事务内完成；并发认领时 SQLite 串行化写事务，
# approval_id 主键冲突即拒绝——不存在“查→写”之间的竞态窗口。
# 注意职责划分：SQLite 管“认领的原子性”，DiskClaimStore 的 fencing 锁
# 管“E 操作期间的执行互斥”，两者不互相替代。Windows 命名互斥锁
# （CreateMutex）只在修正方案中给出部署设计，Linux 模拟内不伪造实现。
class SQLiteClaimStore:
    """审批认领的 SQLite 原子存储（A7，GT 第五轮 P0-2 建议的替代方案）。"""

    def __init__(self, path):
        self.path = path
        self.conn = sqlite3.connect(path, timeout=30.0,
                                    isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS claims ("
            "approval_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, "
            "instance TEXT NOT NULL, claimant_pid INTEGER NOT NULL, "
            "claimed_at TEXT NOT NULL, fencing INTEGER NOT NULL)")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS consumed ("
            "approval_id TEXT PRIMARY KEY)")

    def claim(self, approval_id, run_id, instance, now, fencing=1):
        """原子认领：BEGIN IMMEDIATE → 查已认领 → 插认领记录 →
        同事务插已用镜像 → COMMIT；任一步失败即 ROLLBACK。已认领或
        SQLite 报错一律拒绝（fail-closed）。"""
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.conn.execute(
                    "SELECT approval_id FROM claims WHERE approval_id=?",
                    (approval_id,)).fetchone()
                if row is not None:
                    raise StageRefused("审批已被认领：%s（失败即停止）"
                                       % approval_id)
                self.conn.execute(
                    "INSERT INTO claims (approval_id, run_id, instance, "
                    "claimant_pid, claimed_at, fencing) VALUES "
                    "(?, ?, ?, ?, ?, ?)",
                    (approval_id, run_id, instance, os.getpid(),
                     _iso(now), fencing))
                self.conn.execute(
                    "INSERT OR IGNORE INTO consumed (approval_id) VALUES (?)",
                    (approval_id,))
                self.conn.execute("COMMIT")
            except BaseException:
                try:
                    self.conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        except StageRefused:
            raise
        except sqlite3.Error as exc:
            raise StageRefused("SQLite 认领失败：%r（失败即停止）" % (exc,))
        return {"approval_id": approval_id, "run_id": run_id,
                "instance": instance, "claimant_pid": os.getpid(),
                "claimed_at": _iso(now), "fencing": fencing}

    def is_claimed(self, approval_id):
        row = self.conn.execute(
            "SELECT approval_id FROM claims WHERE approval_id=?",
            (approval_id,)).fetchone()
        return row is not None

    def consumed_list(self):
        rows = self.conn.execute(
            "SELECT approval_id FROM consumed ORDER BY approval_id").fetchall()
        return [r[0] for r in rows]

    def close(self):
        try:
            self.conn.close()
        except sqlite3.Error:
            pass


def _e_phase_append(log_path, run_id, name):
    """E 阶段模拟操作（A7 P0-1）：只向共享日志追加一行，不碰真实
    WAL/数据库/服务。供 _race_e_worker 的阶段调用。"""
    with open(log_path, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (run_id, name))


def _race_e_worker(store_dir, protected_dir, expected_digest, keys_path,
                   approval, run_id, now_iso, log_path, out_queue):
    """双审批并发启动 E 的工作进程（A7 P0-1，T89）：独立加载信任材料、
    验签、取锁、认领、执行 5 步模拟 E 操作、收尾、释放锁；只通过队列
    回传结果，不打印（不污染主进程输出）。"""
    try:
        now = datetime.fromisoformat(now_iso)
        public_keys = load_public_keys_file(keys_path)
        trusted = load_trusted_fingerprints(protected_dir, expected_digest)
        trust = load_trust_with_fingerprints(public_keys, trusted)
        expected = _expected_from_approval(approval)
        store = DiskClaimStore(store_dir)
        run = MockScriptRun(FakeTransport(), logging.getLogger("s23-a7-race-e"),
                            mode="wal-restore",
                            d_marker=make_d_pass_marker(),
                            e_approval=approval, expected=expected,
                            now=now, trust=trust,
                            enforce_trust_root=True, claim_store=store)

        def phase(name):
            def _do():
                _e_phase_append(log_path, run_id, name)
                time.sleep(0.5)
            _do.__name__ = name
            return _do

        res = run.run_stage_e("wal-restore", make_d_pass_marker(),
                              approval, expected, now,
                              e_ops=[phase(n) for n in E_OPERATIONS])
        out_queue.put(("executed", run_id, res))
    except StageRefused as exc:
        out_queue.put(("refused", run_id, str(exc)))
    except Exception as exc:  # noqa: BLE001
        out_queue.put(("error", run_id, repr(exc)))


def _race_takeover_worker(store_dir, run_id, out_queue):
    """双恢复进程竞争接管过期死锁的工作进程（A7 P0-2，T93）：只通过
    队列回传结果。"""
    try:
        store = DiskClaimStore(store_dir)
        store.acquire_lock(run_id)
        with open(store.lock_path, "rb") as f:
            owner = json.loads(f.read().decode("utf-8"))
        out_queue.put(("acquired", run_id, owner.get("fencing")))
    except StageRefused as exc:
        out_queue.put(("refused", run_id, str(exc)))
    except Exception as exc:  # noqa: BLE001
        out_queue.put(("error", run_id, repr(exc)))


def _race_sqlite_worker(db_path, approval_id, run_id, now_iso, out_queue):
    """SQLite 原子认领竞争的工作进程（A7 P0-2，T95）：只通过队列回传
    结果。"""
    try:
        now = datetime.fromisoformat(now_iso)
        store = SQLiteClaimStore(db_path)
        try:
            store.claim(approval_id, run_id, E_INSTANCE, now)
            out_queue.put(("claimed", run_id))
        finally:
            store.close()
    except StageRefused as exc:
        out_queue.put(("refused", run_id, str(exc)))
    except Exception as exc:  # noqa: BLE001
        out_queue.put(("error", run_id, repr(exc)))


def _e_claim_once(store, trust, approval, expected, now):
    """E 入口认领单次尝试（A6 P0-2，供并发测试与 run_stage_e 对照共用）：
    取独占锁 → 验签（签名先行，信任根须在加载时已验证）→ 锁内认领
    （fresh read + 原子写）→ 释放锁。返回认领记录；任一步失败即抛
    StageRefused。锁的持有窗口与 run_stage_e 一致（取锁 → 门禁 →
    认领 → 释放），区别是本函数不做 D 标记核对与样本绑定（并发测试只
    争认领，不重复建模整条门禁链）。注意：本函数只建模“认领”这一段，
    锁的完整持有窗口是 run_stage_e() 的取锁 → 门禁 → 认领 → E 操作 →
    安全收尾 → 释放（A7 P0-1），不要把本函数的短窗口当成 E 全程。"""
    store.acquire_lock(expected.run_id)
    try:
        verify_e_approval(approval, expected, now, trust)
        return store.claim_approval(approval.get("approval_id"),
                                    expected.run_id, expected.instance, now)
    finally:
        store.release_lock(expected.run_id)


def _race_claim_worker(store_dir, protected_dir, expected_digest,
                       keys_path, approval, run_id, now_iso, out_queue):
    """并发认领测试的工作进程（A6 P0-2，T69）：每个进程独立加载信任材料、
    验签、取锁、认领；只通过队列回传结果，不打印（不污染主进程输出）。"""
    try:
        now = datetime.fromisoformat(now_iso)
        public_keys = load_public_keys_file(keys_path)
        trusted = load_trusted_fingerprints(protected_dir, expected_digest)
        trust = load_trust_with_fingerprints(public_keys, trusted)
        expected = _expected_from_approval(approval)
        store = DiskClaimStore(store_dir)
        record = _e_claim_once(store, trust, approval, expected, now)
        out_queue.put(("claimed", record["approval_id"]))
    except StageRefused as exc:
        out_queue.put(("refused", str(exc)))
    except Exception as exc:  # noqa: BLE001
        out_queue.put(("error", repr(exc)))


# ---------------------------------------------------------------- A6 P1-1：撤销清单完整性保护（GT 第四轮 P1-1）
# A5 缺口：撤销清单是普通 JSON 文件（S23-E审批撤销.json），load 时只
# json.loads 成 set，无签名、无链、无防删——删一条撤销记录，审批即恢复
# 有效，且无任何痕迹。
# A6 修法：撤销日志哈希链 + 双人确认签名——每条撤销须凯哥、GT 各自签名
# （规范载荷绑定 prev_hash / approval_id / revoked_by / revoked_at），
# entry_hash 链住上一条；链头哈希登记在受保护基线；加载时逐条验签、验链、
# 核对链头；任一不符即拒绝（fail-closed）。
def _revocation_canonical(prev_hash, approval_id, revoked_by, revoked_at):
    payload = {"prev_hash": prev_hash, "approval_id": approval_id,
               "revoked_by": sorted(revoked_by), "revoked_at": revoked_at}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def make_revocation_entry(prev_hash, approval_id, revoked_by, revoked_at,
                          signers):
    """撤销记录条目（A6 P1-1）：双人确认——revoked_by 须为 ["凯哥", "GT"]，
    两人各自用私钥对规范载荷签名；entry_hash 链住 prev_hash。signers：
    {approver: (sk_bytes, pk_bytes)} 测试密钥。"""
    canonical = _revocation_canonical(prev_hash, approval_id, revoked_by,
                                      revoked_at)
    signatures = {}
    for approver in sorted(revoked_by):
        sk, pk = signers[approver]
        signatures[approver] = _ed25519_signature(
            canonical, sk, pk).hex()
    entry_hash = hashlib.sha256(
        canonical + "".join(signatures[a] for a in sorted(signatures)
                            ).encode("utf-8")).hexdigest()
    return {"prev_hash": prev_hash, "approval_id": approval_id,
            "revoked_by": sorted(revoked_by), "revoked_at": revoked_at,
            "signatures": signatures, "entry_hash": entry_hash}


def verify_revocation_log(entries, public_keys, expected_head_hash):
    """验证撤销日志哈希链（A6 P1-1）：
    - 空日志：链头须为 GENESIS，否则拒绝。
    - 逐条：prev_hash 须等于上一条的 entry_hash（首条为 GENESIS）；
      revoked_by 须为双人 ["凯哥", "GT"]；每条须有双签名且验证通过；
      entry_hash 须等于重算值。
    - 链头 entry_hash 须等于登记的 head 哈希（防整条删除）。
    任一不符即拒绝（fail-closed：撤销记录不可信时不执行 E）。
    返回被撤销的 approval_id 集合。"""
    prev = "GENESIS"
    revoked = set()
    for entry in entries:
        if entry.get("prev_hash") != prev:
            raise StageRefused("撤销日志断链：prev_hash 不符（失败即停止）")
        if sorted(entry.get("revoked_by") or []) != sorted(["凯哥", "GT"]):
            raise StageRefused("撤销记录须凯哥、GT 双人确认（失败即停止）")
        canonical = _revocation_canonical(
            prev, entry.get("approval_id"), entry.get("revoked_by"),
            entry.get("revoked_at"))
        sigs = entry.get("signatures")
        if not isinstance(sigs, dict):
            raise StageRefused("撤销记录缺少签名（失败即停止）")
        for approver in ("凯哥", "GT"):
            sig_hex = sigs.get(approver)
            if not sig_hex:
                raise StageRefused("撤销记录缺少%s的确认签名（失败即停止）"
                                   % approver)
            pk = public_keys.get(approver)
            if pk is None:
                raise StageRefused("撤销验证缺少%s的公钥（失败即停止）"
                                   % approver)
            try:
                sig = bytes.fromhex(sig_hex)
            except Exception:  # noqa: BLE001
                raise StageRefused("撤销记录%s的签名不是合法 hex"
                                   "（失败即停止）" % approver)
            if not _ed25519_checkvalid(sig, canonical, pk):
                raise StageRefused("撤销记录%s的签名验证失败（失败即停止）"
                                   % approver)
        recomputed = hashlib.sha256(
            canonical + "".join(sigs[a] for a in sorted(sigs)
                                ).encode("utf-8")).hexdigest()
        if entry.get("entry_hash") != recomputed:
            raise StageRefused("撤销记录哈希不符：记录可能被篡改"
                               "（失败即停止）")
        revoked.add(entry["approval_id"])
        prev = entry["entry_hash"]
    if prev != expected_head_hash:
        raise StageRefused("撤销日志链头哈希不符：日志可能被删改"
                           "（失败即停止）")
    return revoked


# ---------------------------------------------------------------- A6 P1-2：时间水位受保护存储（GT 第四轮 P1-2）
# A5 缺口：时间水位写入普通 JSON 文件（S23-时间水位.json），只是一个孤立
# 的时间值——系统时间与水位文件同时被改，即可绕过回拨检查；写回是普通
# write_text，写一半崩溃会留坏文件；文件缺失/损坏时无明确处理。
# A6 修法：水位记录哈希链（value_iso / prev_hash / record_hash）+ 原子
# 写入（临时文件 + fsync + os.replace）+ 上一次备份 + 崩溃恢复；加载
# 规则 fail-closed：缺失、解析失败、链哈希不符一律拒绝（须双批准重建
# 基线）；残留 .tmp 说明上次写水位时崩溃，丢弃后用最后一次好记录。
# 水位文件本身的防篡改最终依赖操作系统访问控制（Owner 与 ACL 由 C 阶段
# 静态检查核对，见修正方案第八节 S26）；哈希链保证“改了能发现”，
# ACL 保证“改不了”。
class WatermarkStore:
    """时间水位的受保护存储（A6 P1-2）。"""

    def __init__(self, directory):
        self.path = os.path.join(directory, "S23-时间水位.json")
        self.tmp_path = self.path + ".tmp"
        self.backup_path = self.path + ".bak"

    @staticmethod
    def _verify_record(record):
        if not isinstance(record, dict):
            raise StageRefused("时间水位不是记录对象（失败即停止）")
        value = record.get("value_iso")
        prev = record.get("prev_hash")
        if not isinstance(value, str) or not isinstance(prev, str):
            raise StageRefused("时间水位字段缺失（失败即停止）")
        try:
            moment = datetime.fromisoformat(value)
        except Exception:  # noqa: BLE001
            raise StageRefused("时间水位时间无法解析（失败即停止）")
        if moment.tzinfo is None or moment.utcoffset() != timedelta(hours=8):
            raise StageRefused("时间水位时区不是 CST（+08:00）（失败即停止）")
        canonical = json.dumps({"value_iso": value, "prev_hash": prev},
                               sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        if record.get("record_hash") != hashlib.sha256(canonical).hexdigest():
            raise StageRefused("时间水位哈希不符：记录可能被篡改"
                               "（失败即停止）")

    @staticmethod
    def genesis_record(value):
        """创世水位记录（基线建立时由双批准写入，prev_hash 为 GENESIS）。"""
        canonical = json.dumps({"value_iso": _iso(value),
                                "prev_hash": "GENESIS"},
                               sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        return {"value_iso": _iso(value), "prev_hash": "GENESIS",
                "record_hash": hashlib.sha256(canonical).hexdigest()}

    def load(self):
        """加载水位记录（fail-closed）：缺失、解析失败、链哈希不符一律
        拒绝；不默认通过、不猜一个旧值。"""
        try:
            with open(self.path, "rb") as f:
                raw = f.read()
        except OSError as exc:
            raise StageRefused("时间水位缺失：%r，须双批准重建基线"
                               "（失败即停止）" % (exc,))
        try:
            record = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            raise StageRefused("时间水位无法解析（失败即停止）")
        self._verify_record(record)
        return record

    def advance(self, now):
        """水位只进不退：now 须晚于当前水位，否则拒绝；新记录链住旧
        record_hash；先备份旧记录，再原子写入新记录。"""
        current = self.load()
        current_value = datetime.fromisoformat(current["value_iso"])
        if now <= current_value:
            raise StageRefused("时间水位不前进：疑似时钟回拨（失败即停止）")
        record = {"value_iso": _iso(now),
                  "prev_hash": current["record_hash"]}
        canonical = json.dumps({"value_iso": record["value_iso"],
                                "prev_hash": record["prev_hash"]},
                               sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        record["record_hash"] = hashlib.sha256(canonical).hexdigest()
        with open(self.backup_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(current, sort_keys=True, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        with open(self.tmp_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True, ensure_ascii=False))
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.tmp_path, self.path)
        return record

    def recover_temp(self):
        """崩溃恢复：残留 .tmp 说明上次写水位时崩溃——临时文件丢弃，
        最后一次好记录不受影响。返回是否清理过残留。"""
        if os.path.exists(self.tmp_path):
            os.unlink(self.tmp_path)
            return True
        return False


# ---------------------------------------------------------------- A7 P1：水位真正可验证的追加式历史链
# GT 第五轮 P1：A6 的 WatermarkStore 只有单条记录，load() 只验当前记录
# 自身 SHA-256、不验完整历史链、不与独立保存的最新链头比对，攻击者可
# 重算较早时间的有效记录回滚；recover_temp() 只删残留临时文件、不实际
# 恢复 .bak。
# A7 修法：历史文件只追加不改写 + 锚点文件独立存放 + .bak 经验证才恢复。
class WatermarkHistory:
    """时间水位追加式历史链（A7，GT 第五轮 P1）：
    - 历史文件 S23-时间水位-历史.jsonl（工作目录）：只追加不改写；
      每条记录 {seq, value_iso, prev_hash, record_hash}，record_hash =
      SHA-256(规范 JSON(seq, value_iso, prev_hash))，prev_hash 链住上一
      条 record_hash；seq 从 0 连续，value_iso 严格递增。
    - 锚点文件 S23-时间水位-链头.jsonl（独立受保护目录）：同样只追加；
      每条锚点 {seq, head_hash, value_iso, prev_anchor_hash,
      anchor_hash}，anchor_hash 链住上一条锚点；锚点须与历史链头逐项
      一致（seq / head_hash / value_iso）。
    - .bak：上一次推进前历史文件的完整副本（崩溃恢复用）；恢复时须
      先验 .bak 自身链完整、再验其链头与锚点一致，否则拒绝，不静默回滚。
    - load() 全链验证：历史链逐条重算、锚点链逐条重算、两头一致；
      任一不符即拒绝（fail-closed）。哈希链是防篡改证据，不是防篡改
      证明——锚点目录的 ACL 仍是最终边界（见修正方案）。"""

    def __init__(self, directory, protected_dir):
        self.directory = directory
        self.protected_dir = protected_dir
        self.history_path = os.path.join(
            directory, "S23-时间水位-历史.jsonl")
        self.anchor_path = os.path.join(
            protected_dir, "S23-时间水位-链头.jsonl")
        self.backup_path = self.history_path + ".bak"
        self.tmp_path = self.history_path + ".tmp"

    @staticmethod
    def _record_hash(seq, value_iso, prev_hash):
        canonical = json.dumps({"seq": seq, "value_iso": value_iso,
                                "prev_hash": prev_hash},
                               sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @staticmethod
    def _anchor_hash(seq, head_hash, value_iso, prev_anchor_hash):
        canonical = json.dumps({"seq": seq, "head_hash": head_hash,
                                "value_iso": value_iso,
                                "prev_anchor_hash": prev_anchor_hash},
                               sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    @classmethod
    def genesis_record(cls, value):
        """创世水位记录（seq 0，prev_hash 为 GENESIS）。"""
        rec = {"seq": 0, "value_iso": _iso(value), "prev_hash": "GENESIS"}
        rec["record_hash"] = cls._record_hash(0, rec["value_iso"], "GENESIS")
        return rec

    @classmethod
    def genesis_anchor(cls, head_record):
        """创世锚点（seq 0，prev_anchor_hash 为 GENESIS，锚定创世记录）。"""
        anc = {"seq": 0, "head_hash": head_record["record_hash"],
               "value_iso": head_record["value_iso"],
               "prev_anchor_hash": "GENESIS"}
        anc["anchor_hash"] = cls._anchor_hash(
            0, anc["head_hash"], anc["value_iso"], "GENESIS")
        return anc

    def init_genesis(self, value):
        """建立基线（仅测试与双批准建基线用）：历史与锚点各写创世行，
        各自 fsync；已存在文件时拒绝（不覆盖已有链）。"""
        if os.path.exists(self.history_path) or os.path.exists(self.anchor_path):
            raise StageRefused("水位历史链已存在：不得重复建基线"
                               "（失败即停止）")
        rec = self.genesis_record(value)
        anc = self.genesis_anchor(rec)
        self._append_line(self.history_path, rec)
        self._append_line(self.anchor_path, anc)
        return rec

    @staticmethod
    def _append_line(path, record):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True, ensure_ascii=False)
                    + "\n")
            f.flush()
            os.fsync(f.fileno())

    @staticmethod
    def _read_jsonl(path, what):
        try:
            with open(path, "rb") as f:
                raw = f.read()
        except OSError as exc:
            raise StageRefused("%s缺失：%r，须双批准重建基线"
                               "（失败即停止）" % (what, exc))
        records = []
        try:
            for line in raw.decode("utf-8").splitlines():
                if line.strip():
                    records.append(json.loads(line))
        except Exception:  # noqa: BLE001
            raise StageRefused("%s无法解析（失败即停止）" % what)
        if not records:
            raise StageRefused("%s为空（失败即停止）" % what)
        return records

    @classmethod
    def _verify_history(cls, records):
        """逐条重算历史链：seq 从 0 连续、每条哈希重算一致、prev_hash
        链住上一条、value_iso 严格递增且为 CST 时区。"""
        for i, rec in enumerate(records):
            if rec.get("seq") != i:
                raise StageRefused("时间水位历史链 seq 不连续：第 %d 条"
                                   " seq=%r（失败即停止）" % (i, rec.get("seq")))
            if i == 0:
                if rec.get("prev_hash") != "GENESIS":
                    raise StageRefused("时间水位历史链创世 prev_hash 不符"
                                       "（失败即停止）")
            elif rec.get("prev_hash") != records[i - 1].get("record_hash"):
                raise StageRefused("时间水位历史链断链：第 %d 条 prev_hash"
                                   " 与上一条不符（失败即停止）" % i)
            if rec.get("record_hash") != cls._record_hash(
                    rec.get("seq"), rec.get("value_iso"), rec.get("prev_hash")):
                raise StageRefused("时间水位历史链哈希不符：第 %d 条"
                                   "（失败即停止）" % i)
            try:
                moment = datetime.fromisoformat(rec["value_iso"])
            except Exception:  # noqa: BLE001
                raise StageRefused("时间水位时间无法解析：第 %d 条"
                                   "（失败即停止）" % i)
            if moment.tzinfo is None or moment.utcoffset() != timedelta(hours=8):
                raise StageRefused("时间水位时区不是 CST（+08:00）：第 %d 条"
                                   "（失败即停止）" % i)
            if i > 0:
                prev = datetime.fromisoformat(records[i - 1]["value_iso"])
                if moment <= prev:
                    raise StageRefused("时间水位不递增：第 %d 条"
                                       "（失败即停止）" % i)

    @classmethod
    def _verify_anchor(cls, records):
        """逐条重算锚点链：seq 从 0 连续、每条 anchor_hash 重算一致、
        prev_anchor_hash 链住上一条锚点。"""
        for i, anc in enumerate(records):
            if anc.get("seq") != i:
                raise StageRefused("时间水位锚点链 seq 不连续：第 %d 条"
                                   "（失败即停止）" % i)
            if i == 0:
                if anc.get("prev_anchor_hash") != "GENESIS":
                    raise StageRefused("时间水位锚点链创世 prev 不符"
                                       "（失败即停止）")
            elif anc.get("prev_anchor_hash") != records[i - 1].get("anchor_hash"):
                raise StageRefused("时间水位锚点链断链：第 %d 条"
                                   "（失败即停止）" % i)
            if anc.get("anchor_hash") != cls._anchor_hash(
                    anc.get("seq"), anc.get("head_hash"),
                    anc.get("value_iso"), anc.get("prev_anchor_hash")):
                raise StageRefused("时间水位锚点链哈希不符：第 %d 条"
                                   "（失败即停止）" % i)

    def load(self):
        """加载并全链验证（fail-closed）：历史链逐条重算、锚点链逐条
        重算、两头（seq / head_hash / value_iso）逐项一致；任一不符
        即拒绝，不默认通过、不猜一个旧值。返回 (历史链头, 锚点链头)。"""
        history = self._read_jsonl(self.history_path, "时间水位历史")
        anchor = self._read_jsonl(self.anchor_path, "时间水位锚点")
        self._verify_history(history)
        self._verify_anchor(anchor)
        h_head, a_head = history[-1], anchor[-1]
        if (h_head["seq"] != a_head["seq"]
                or h_head["record_hash"] != a_head["head_hash"]
                or h_head["value_iso"] != a_head["value_iso"]):
            raise StageRefused("时间水位链头与锚点不一致：疑似回滚或篡改"
                               "（失败即停止）")
        # A8 P1-1：.bak 交叉核对——.bak 是上一次推进前的历史副本，其链头
        # 正常比当前链头恰好老一个 seq；若 .bak 链头比当前链头还新，说明
        # 历史与锚点被同时回滚到了更早的一致状态（上面的两头核对已通过），
        # 拒绝，不静默接受回滚。残留限制：回滚目标恰好等于 .bak 状态时
        # 本检查不触发，须靠锚点目录 ACL 兜底（见修正方案）。
        if os.path.exists(self.backup_path):
            bak = self._read_jsonl(self.backup_path, "时间水位备份")
            self._verify_history(bak)
            if bak[-1]["seq"] > h_head["seq"]:
                raise StageRefused("时间水位备份比当前历史更新：疑似历史"
                                   "与锚点同时回滚（失败即停止）")
        return h_head, a_head

    def _refresh_backup(self):
        """推进前刷新 .bak：把当前历史文件完整复制为 .bak（临时文件 +
        fsync + os.replace 原子落盘），供崩溃恢复用。"""
        tmp_path = self.backup_path + ".tmp"
        with open(self.history_path, "rb") as src_f:
            data = src_f.read()
        with open(tmp_path, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.backup_path)

    def advance(self, now):
        """水位只进不退：now 须晚于当前链头，否则拒绝；先预检锚点可写，
        再刷新 .bak、依次追加历史行与锚点行（各带 fsync）。锚点追加失败
        时历史已推进、两头不一致，下次加载即拒绝（fail-closed，须人工恢复，
        不静默抹掉已推进的历史）。A9 P1-1/T138：预检在任何历史写操作之前
        拒绝，锚点不可写时历史文件不动、不产生半推进记录；预检只能关闭
        “锚点确定不可写”这一确定情形，预检通过后锚点写盘仍可能失败（竞态），
        彼时仍按旧规则 fail-closed（下次加载即拒绝），不是 TOCTOU 证明。"""
        # A9 P1-1：推进前先验锚点可写（只追加打开，不建文件、不写内容）。
        try:
            _afd = os.open(self.anchor_path, os.O_WRONLY | os.O_APPEND)
            os.close(_afd)
        except OSError as exc:
            raise StageRefused("锚点不可写：拒绝推进水位，历史未改动"
                               "（%r）" % (exc,))
        head, _anchor = self.load()
        head_value = datetime.fromisoformat(head["value_iso"])
        if now <= head_value:
            raise StageRefused("时间水位不前进：疑似时钟回拨（失败即停止）")
        self._refresh_backup()
        seq = head["seq"] + 1
        record = {"seq": seq, "value_iso": _iso(now),
                  "prev_hash": head["record_hash"]}
        record["record_hash"] = self._record_hash(
            seq, record["value_iso"], record["prev_hash"])
        anchor = {"seq": seq, "head_hash": record["record_hash"],
                  "value_iso": record["value_iso"],
                  "prev_anchor_hash": _anchor["anchor_hash"]}
        anchor["anchor_hash"] = self._anchor_hash(
            seq, anchor["head_hash"], anchor["value_iso"],
            anchor["prev_anchor_hash"])
        self._append_line(self.history_path, record)
        try:
            self._append_line(self.anchor_path, anchor)
        except OSError as exc:
            raise StageRefused("锚点追加失败：历史已推进但锚点未落盘，"
                               "链头不一致，下次加载即拒绝（%r）" % (exc,))
        return record

    def recover(self):
        """崩溃恢复（A7）：清残留 .tmp；load() 通过即无事可做；load()
        失败时，若 .bak 存在且自身链完整、其链头与锚点一致，则从 .bak
        原子恢复历史文件并重验；否则拒绝，不静默回滚。返回动作清单。"""
        actions = []
        if os.path.exists(self.tmp_path):
            os.unlink(self.tmp_path)
            actions.append("removed-tmp")
        try:
            self.load()
            return actions  # 链完好，无须恢复
        except StageRefused:
            pass
        try:
            bak_records = self._read_jsonl(self.backup_path, "时间水位备份")
            self._verify_history(bak_records)
        except StageRefused as exc:
            actions.append("bak-unusable")
            raise StageRefused("时间水位链损坏且备份不可用：须双批准重建"
                               "基线（失败即停止）")
        anchor = self._read_jsonl(self.anchor_path, "时间水位锚点")
        self._verify_anchor(anchor)
        bak_head, a_head = bak_records[-1], anchor[-1]
        if (bak_head["seq"] != a_head["seq"]
                or bak_head["record_hash"] != a_head["head_hash"]):
            actions.append("bak-stale")
            raise StageRefused("备份链头与锚点不一致：备份已过期，拒绝回滚"
                               "（失败即停止）")
        tmp_path = self.history_path + ".restore"
        with open(tmp_path, "w", encoding="utf-8") as f:
            for rec in bak_records:
                f.write(json.dumps(rec, sort_keys=True, ensure_ascii=False)
                        + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, self.history_path)
        self.load()  # 恢复后重验
        actions.append("restored-from-bak")
        return actions


# ---------------------------------------------------------------- A6 P1-3：run_id 只在 D 分支生成（GT 第四轮 P1-3）
# A5 缺口（已核实）：修正方案 main() 示例在分支前生成
# run_id = "S23-RUN-" + uuid.uuid4().hex，与注释“E 只读取 D 的 run_id、
# 不生成新值”不一致；--wal-restore 模式下生成的 run_id 无人用，却留在
# 局部变量里，后续一旦被误用即造成“E 的 run_id 与 D 不一致却通过”的
# 假象。A6 改为只在 D 分支生成，E 分支只加载 D 标记及经过验证的审批。
class RunIdCounter:
    """run_id 生成计数器（A6 P1-3）：只用于证明 D/E 分支的生成行为；
    真实脚本里 run_id 由 uuid.uuid4() 生成，模拟内用确定性派生保证
    重跑输出逐行一致。"""

    def __init__(self):
        self.count = 0

    def generate(self):
        self.count += 1
        return "S23-RUN-" + hashlib.sha256(
            ("s23-a6-run-id-%d" % self.count).encode("utf-8")).hexdigest()[:32]


def run_d_process_with_run_id(logger, run_id):
    """run_d_process 的 run_id 参数版（A6 P1-3）：D 分支生成 run_id 一次，
    随 D 标记文件传给 E。"""
    transport = FakeTransport()
    client = LoopbackClient(transport, logger)
    expected = ExpectedContext(E_INSTANCE, E_D_MARKER_VALUE, run_id=run_id)
    run = MockScriptRun(transport, logger, mode="auth-only",
                        expected=expected)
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


def script_main_dispatch(mode, disk, counter, logger, trust=None,
                         approval_override=None):
    """建模修正后 main() 的分支结构（A6 P1-3）：
    - D 分支（--auth-only）：生成 run_id 一次（counter +1），认证通过
      后写 D 通过标记（标记内 run_id 即本次生成值）。
    - E 分支（--wal-restore）：不生成 run_id（counter 不变）；run_id
      只从 D 标记文件与已验证审批加载；两者不一致即拒绝。
    disk：D 分支返回新快照；E 分支读入 D 快照（只读 JSON 字符串）。
    trust：E 分支用的信任材料（须带指纹且 enforce_trust_root=True；
    传 None 时走 A5 旧路径，仅旧测试用）。approval_override：测试用，
    覆盖自动签发的审批（T86 传 run_id 不符的审批）。"""
    if mode == "auth-only":
        run_id = counter.generate()
        _run, new_disk = run_d_process_with_run_id(logger, run_id)
        return ({"auth": "pass"}, run_id, new_disk)
    if mode == "wal-restore":
        disk_copy = json.loads(json.dumps(disk))
        d_marker = json.loads(
            disk_copy["00-审批与基线/S23认证通过.json"])
        restore_evidence = json.loads(
            disk_copy["05-完整性验证/S23恢复结果.json"])
        restored_sample = json.loads(
            disk_copy["04-备份与恢复/S23恢复验证.db样本.json"])
        if approval_override is not None:
            approval = approval_override
        else:
            approval = make_signed_e_approval(
                d_marker=d_marker["marker"], run_id=d_marker["run_id"])
        expected = _expected_from_approval(approval)
        run = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                            d_marker=d_marker, e_approval=approval,
                            expected=expected, now=E_NOW_IN_WINDOW,
                            trust=trust, enforce_trust_root=True,
                            restored_sample=restored_sample,
                            expected_sample=restore_evidence["expected_sample"])
        result = run.main_entry(FakeTransport())
        return ({"e": result}, expected.run_id, None)
    raise StageRefused("未指定模式：须显式 --auth-only 或 --wal-restore")


# ---------------------------------------------------------------- A6 磁盘测试脚手架
def _a6_disk_setup(approval_id=E_APPROVAL_ID, run_id=E_RUN_ID):
    """A6 磁盘测试脚手架：在临时目录下建“项目目录”（公钥文件、审批文件、
    claims/）与“独立受保护基线目录”（指纹文件），返回各路径与已签发审批。
    调用方负责 shutil.rmtree 清理。"""
    base = tempfile.mkdtemp(prefix="s23-a6-")
    project_dir = os.path.join(base, "project")
    protected_dir = os.path.join(base, "protected")
    os.makedirs(project_dir)
    os.makedirs(protected_dir)
    keys_hex = {who: pk.hex() for who, pk in TEST_PUBLIC_KEYS.items()}
    keys_path = os.path.join(project_dir, "S23-审批公钥.json")
    with open(keys_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(keys_hex, sort_keys=True, ensure_ascii=False))
    fps = {who: _key_fingerprint(pk) for who, pk in TEST_PUBLIC_KEYS.items()}
    fp_bytes = _canonical_fingerprint_file(fps)
    fp_path = os.path.join(protected_dir, "S23-审批公钥指纹.json")
    with open(fp_path, "wb") as f:
        f.write(fp_bytes)
    digest = hashlib.sha256(fp_bytes).hexdigest()
    approval = make_signed_e_approval(run_id=run_id, approval_id=approval_id)
    approval_path = os.path.join(project_dir, "S23-E审批.json")
    with open(approval_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(approval, sort_keys=True, ensure_ascii=False))
    return {"base": base, "project_dir": project_dir,
            "protected_dir": protected_dir, "keys_path": keys_path,
            "fp_path": fp_path, "digest": digest, "approval": approval,
            "approval_path": approval_path}

def _a7_wm_setup():
    """A7 水位历史链测试脚手架：在临时目录下建工作目录与独立受保护
    目录，建创世基线（seq 0）；调用方负责 shutil.rmtree 清理。"""
    base = tempfile.mkdtemp(prefix="s23-a7-wm-")
    work = os.path.join(base, "work")
    prot = os.path.join(base, "protected")
    os.makedirs(work)
    os.makedirs(prot)
    wm = WatermarkHistory(work, prot)
    wm.init_genesis(E_APPROVED_AT)
    return base, wm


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

    # ---- A6 新增测试 T61-T86（GT 第四轮独立审查：P0-1、P0-2、P1-1、P1-2、P1-3）----
    # T61（P0-1）：正确公钥 + 登记指纹 → 指纹验证通过，E 入口全开。
    try:
        trust61 = _a6_test_trust()
        ok61 = verify_trust_root(trust61)
        run61 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                              d_marker=make_d_pass_marker(),
                              e_approval=make_signed_e_approval(),
                              expected=DEFAULT_EXPECTED,
                              now=E_NOW_IN_WINDOW, trust=trust61,
                              enforce_trust_root=True)
        res61 = run61.main_entry(FakeTransport())
        check("T61", ok61 and res61 == "entered-but-not-executed",
              "指纹验证通过；E 入口全开（信任根闭环后验签才有意义）")
    except Exception as exc:  # noqa: BLE001
        check("T61", False, "失败：%r" % exc)

    # T62（P0-1）：攻击者同时替换公钥文件与审批文件（自签自验攻击）→
    # 指纹不符即拒绝，且拒绝原因须是“指纹”，不是签名（签名本身会通过，
    # 因为公钥也被换了——这正是 A5 的缺口）。
    try:
        atk_keys62 = {"凯哥": _ATK_TEST_PK, "GT": _ATK_TEST_PK}
        real_fps62 = {who: _key_fingerprint(pk)
                      for who, pk in TEST_PUBLIC_KEYS.items()}
        real_digest62 = hashlib.sha256(
            _canonical_fingerprint_file(real_fps62)).hexdigest()
        trust62 = ApprovalTrust(atk_keys62, fingerprints=real_fps62,
                                fingerprint_baseline_digest=real_digest62)
        run62 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                              d_marker=make_d_pass_marker(),
                              e_approval=_attacker_approval(),
                              expected=DEFAULT_EXPECTED,
                              now=E_NOW_IN_WINDOW, trust=trust62,
                              enforce_trust_root=True)
        try:
            run62.main_entry(FakeTransport())
            check("T62", False, "攻击者自签自验未被拒绝")
        except StageRefused as exc:
            check("T62", "指纹" in str(exc),
                  "攻击者替换公钥+审批（自签自验）被指纹检查拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T62", False, "失败：%r" % exc)

    # T63（P0-1）：只替换公钥文件（审批仍为真实签名）→ 指纹不符即拒绝。
    try:
        atk_keys63 = {"凯哥": _ATK_TEST_PK, "GT": _ATK_TEST_PK}
        real_fps63 = {who: _key_fingerprint(pk)
                      for who, pk in TEST_PUBLIC_KEYS.items()}
        real_digest63 = hashlib.sha256(
            _canonical_fingerprint_file(real_fps63)).hexdigest()
        trust63 = ApprovalTrust(atk_keys63, fingerprints=real_fps63,
                                fingerprint_baseline_digest=real_digest63)
        try:
            verify_trust_root(trust63)
            check("T63", False, "只换公钥未被拒绝")
        except StageRefused as exc:
            check("T63", "指纹" in str(exc), "只换公钥即拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T63", False, "失败：%r" % exc)

    # T64（P0-1）：指纹文件本身被篡改 → 加载时摘要不符即拒绝；
    # 未篡改的指纹文件加载通过（对照）。
    try:
        setup64 = _a6_disk_setup()
        try:
            trusted64 = load_trusted_fingerprints(setup64["protected_dir"],
                                                  setup64["digest"])
            ok_load64 = (trusted64.fingerprints ==
                         {who: _key_fingerprint(pk)
                          for who, pk in TEST_PUBLIC_KEYS.items()})
            data64 = json.loads(open(setup64["fp_path"], "rb").read()
                                .decode("utf-8"))
            gt_fp64 = data64["GT"]
            data64["GT"] = ("0" if gt_fp64[0] != "0" else "1") + gt_fp64[1:]
            with open(setup64["fp_path"], "w", encoding="utf-8") as f:
                f.write(json.dumps(data64, sort_keys=True,
                                   ensure_ascii=False))
            try:
                load_trusted_fingerprints(setup64["protected_dir"],
                                          setup64["digest"])
                check("T64", False, "指纹文件被篡改未被拒绝")
            except StageRefused as exc:
                check("T64", ok_load64 and "完整性" in str(exc),
                      "未篡改指纹加载通过；篡改后摘要不符即拒绝：%s" % exc)
        finally:
            shutil.rmtree(setup64["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T64", False, "失败：%r" % exc)

    # T65（P0-1）：指纹缺失 → 拒绝。两种子情形：(a) 指纹文件缺 GT 指纹；
    # (b) 信任对象根本未登记指纹。
    try:
        setup65 = _a6_disk_setup()
        try:
            data65 = json.loads(open(setup65["fp_path"], "rb").read()
                                .decode("utf-8"))
            del data65["GT"]
            raw65 = _canonical_fingerprint_file(data65)
            with open(setup65["fp_path"], "wb") as f:
                f.write(raw65)
            digest65 = hashlib.sha256(raw65).hexdigest()
            try:
                load_trusted_fingerprints(setup65["protected_dir"], digest65)
                a_ok65 = False
            except StageRefused:
                a_ok65 = True
            trust65 = ApprovalTrust(TEST_PUBLIC_KEYS)
            try:
                verify_trust_root(trust65)
                b_ok65 = False
            except StageRefused as exc:
                b_ok65 = "未登记" in str(exc)
            check("T65", a_ok65 and b_ok65,
                  "指纹文件缺 GT 指纹即拒绝；信任对象未登记指纹即拒绝")
        finally:
            shutil.rmtree(setup65["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T65", False, "失败：%r" % exc)

    # T66（P0-1）：合法轮换（双签名）→ 新密钥通过、旧审批拒绝；
    # 单方签名轮换 → 拒绝。
    try:
        old_trust66 = _a6_test_trust()
        new_keys66 = {"凯哥": _ROT_KAI_PK, "GT": _ROT_GT_PK}
        new_fps66 = {who: _key_fingerprint(pk)
                     for who, pk in new_keys66.items()}
        prev_head66 = hashlib.sha256(
            _canonical_fingerprint_file(
                old_trust66.fingerprints)).hexdigest()
        canonical66 = _rotation_canonical(new_fps66, prev_head66)
        sigs66 = {}
        for who66, sk66 in (("凯哥", _KAI_TEST_SK), ("GT", _GT_TEST_SK)):
            sigs66[who66] = _ed25519_signature(
                canonical66, sk66, _ed25519_publickey(sk66)).hex()
        new_trust66 = rotate_trust_root(old_trust66, new_keys66, new_fps66,
                                        sigs66)
        ok_new66 = verify_trust_root(new_trust66)
        new_sks66 = {"凯哥": (_ROT_KAI_SK, _ROT_KAI_PK),
                     "GT": (_ROT_GT_SK, _ROT_GT_PK)}
        new_approval66 = _signed_approval_with(new_sks66)
        run66 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                              d_marker=make_d_pass_marker(),
                              e_approval=new_approval66,
                              expected=DEFAULT_EXPECTED,
                              now=E_NOW_IN_WINDOW, trust=new_trust66,
                              enforce_trust_root=True)
        ok_entry66 = (run66.main_entry(FakeTransport())
                      == "entered-but-not-executed")
        try:
            verify_trust_root(ApprovalTrust(
                TEST_PUBLIC_KEYS, fingerprints=new_fps66,
                fingerprint_baseline_digest=new_trust66.fingerprint_baseline_digest))
            old_ok66 = False
        except StageRefused:
            old_ok66 = True
        try:
            rotate_trust_root(old_trust66, new_keys66, new_fps66,
                              {"凯哥": sigs66["凯哥"]})
            single_ok66 = False
        except StageRefused:
            single_ok66 = True
        check("T66", ok_new66 and ok_entry66 and old_ok66 and single_ok66,
              "双签名轮换通过：新密钥验签通过、旧审批指纹不符拒绝、"
              "单方签名轮换拒绝")
    except Exception as exc:  # noqa: BLE001
        check("T66", False, "失败：%r" % exc)

    # T67（P0-1）：指纹检查在签名验证之前。攻击者密钥 + 攻击者审批：
    # 若先验签，签名会通过（公钥也被换了）；拒绝原因须是“指纹”，
    # 证明指纹检查先行且是拦住攻击的那道门。
    try:
        atk_keys67 = {"凯哥": _ATK_TEST_PK, "GT": _ATK_TEST_PK}
        real_fps67 = {who: _key_fingerprint(pk)
                      for who, pk in TEST_PUBLIC_KEYS.items()}
        real_digest67 = hashlib.sha256(
            _canonical_fingerprint_file(real_fps67)).hexdigest()
        trust67 = ApprovalTrust(atk_keys67, fingerprints=real_fps67,
                                fingerprint_baseline_digest=real_digest67)
        sig_ok67 = _verify_e_approval_signature(_attacker_approval(),
                                                E_NOW_IN_WINDOW, trust67)
        run67 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                              d_marker=make_d_pass_marker(),
                              e_approval=_attacker_approval(),
                              expected=DEFAULT_EXPECTED,
                              now=E_NOW_IN_WINDOW, trust=trust67,
                              enforce_trust_root=True)
        try:
            run67.main_entry(FakeTransport())
            check("T67", False, "攻击未被拒绝")
        except StageRefused as exc:
            check("T67", sig_ok67 and "指纹" in str(exc),
                  "无指纹检查时攻击者验签会通过（缺口实证）；有指纹检查"
                  "时先行拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T67", False, "失败：%r" % exc)

    # T68（P0-2）：顺序二次认领 → 第二次拒绝（审批已认领）。
    try:
        setup68 = _a6_disk_setup()
        try:
            store68 = DiskClaimStore(setup68["project_dir"])
            approval68 = setup68["approval"]
            expected68 = _expected_from_approval(approval68)
            run68a = MockScriptRun(FakeTransport(), logger,
                                   mode="wal-restore",
                                   d_marker=make_d_pass_marker(),
                                   e_approval=approval68, expected=expected68,
                                   now=E_NOW_IN_WINDOW,
                                   trust=_a6_test_trust(),
                                   enforce_trust_root=True,
                                   claim_store=store68)
            res68a = run68a.main_entry(FakeTransport())
            claim68 = store68.read_claim(E_APPROVAL_ID)
            run68b = MockScriptRun(FakeTransport(), logger,
                                   mode="wal-restore",
                                   d_marker=make_d_pass_marker(),
                                   e_approval=approval68, expected=expected68,
                                   now=E_NOW_IN_WINDOW,
                                   trust=_a6_test_trust(),
                                   enforce_trust_root=True,
                                   claim_store=store68)
            try:
                run68b.main_entry(FakeTransport())
                check("T68", False, "二次认领未被拒绝")
            except StageRefused as exc:
                check("T68", res68a == "entered-but-not-executed"
                      and claim68 is not None
                      and claim68["run_id"] == E_RUN_ID
                      and ("认领" in str(exc) or "已用" in str(exc)),
                      "首次认领成功并落盘；二次认领被拒绝：%s" % exc)
        finally:
            shutil.rmtree(setup68["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T68", False, "失败：%r" % exc)

    # T69（P0-2）：真实多进程并发竞争——8 个独立进程同时认领同一审批，
    # 只允许一个成功。不是两个顺序调用，是真正的并发。
    try:
        setup69 = _a6_disk_setup()
        try:
            store_dir69 = setup69["project_dir"]
            try:
                ctx69 = multiprocessing.get_context("fork")
            except Exception:  # noqa: BLE001
                ctx69 = multiprocessing.get_context("spawn")
            queue69 = ctx69.Queue()
            workers69 = []
            for _i in range(8):
                p69 = ctx69.Process(
                    target=_race_claim_worker,
                    args=(store_dir69, setup69["protected_dir"],
                          setup69["digest"], setup69["keys_path"],
                          setup69["approval"], E_RUN_ID,
                          _iso(E_NOW_IN_WINDOW), queue69))
                workers69.append(p69)
            for p69 in workers69:
                p69.start()
            for p69 in workers69:
                p69.join(timeout=60)
            alive69 = [p69 for p69 in workers69 if p69.is_alive()]
            for p69 in alive69:
                p69.terminate()
            for p69 in alive69:
                p69.join(timeout=5)
            results69 = []
            while True:
                try:
                    results69.append(queue69.get_nowait())
                except Exception:  # noqa: BLE001
                    break
            claimed69 = [r for r in results69 if r[0] == "claimed"]
            refused69 = [r for r in results69 if r[0] == "refused"]
            errors69 = [r for r in results69 if r[0] == "error"]
            store69 = DiskClaimStore(store_dir69)
            claim69 = store69.read_claim(E_APPROVAL_ID)
            check("T69", len(results69) == 8 and len(claimed69) == 1
                  and len(refused69) == 7 and not errors69
                  and not alive69 and claim69 is not None,
                  "8 进程并发认领：恰 1 个成功、7 个拒绝、0 异常；"
                  "认领记录落盘唯一（成功者 %s）"
                  % (claimed69[0][1] if claimed69 else "无"))
        finally:
            shutil.rmtree(setup69["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T69", False, "失败：%r" % exc)

    # T70（P0-2）：真实多线程并发竞争——8 个线程同时认领同一审批，
    # 只允许一个成功（锁是文件锁，线程只是争用者，机制与进程相同）。
    try:
        setup70 = _a6_disk_setup()
        try:
            store70 = DiskClaimStore(setup70["project_dir"])
            trusted70 = load_trusted_fingerprints(setup70["protected_dir"],
                                                  setup70["digest"])
            keys70 = load_public_keys_file(setup70["keys_path"])
            approval70 = setup70["approval"]
            expected70 = _expected_from_approval(approval70)
            barrier70 = threading.Barrier(8)
            results70 = []
            lock70 = threading.Lock()

            def attempt70():
                trust_t = load_trust_with_fingerprints(keys70, trusted70)
                try:
                    barrier70.wait(timeout=30)
                except Exception as exc:  # noqa: BLE001
                    with lock70:
                        results70.append(("error", repr(exc)))
                    return
                try:
                    record70 = _e_claim_once(store70, trust_t, approval70,
                                             expected70, E_NOW_IN_WINDOW)
                    outcome70 = ("claimed", record70["approval_id"])
                except StageRefused as exc:
                    outcome70 = ("refused", str(exc))
                except Exception as exc:  # noqa: BLE001
                    outcome70 = ("error", repr(exc))
                with lock70:
                    results70.append(outcome70)

            threads70 = [threading.Thread(target=attempt70)
                         for _ in range(8)]
            for t70 in threads70:
                t70.start()
            for t70 in threads70:
                t70.join(timeout=60)
            alive70 = [t70 for t70 in threads70 if t70.is_alive()]
            claimed70 = [r for r in results70 if r[0] == "claimed"]
            refused70 = [r for r in results70 if r[0] == "refused"]
            errors70 = [r for r in results70 if r[0] == "error"]
            check("T70", len(results70) == 8 and len(claimed70) == 1
                  and len(refused70) == 7 and not errors70 and not alive70,
                  "8 线程并发认领：恰 1 个成功、7 个拒绝、0 异常")
        finally:
            shutil.rmtree(setup70["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T70", False, "失败：%r" % exc)

    # T71（P0-2）：认领写入失败即停止，不带未记录的已用状态执行 E；
    # 修复后可恢复认领（审批仍未用）。
    try:
        setup71 = _a6_disk_setup()
        try:
            store71 = DiskClaimStore(setup71["project_dir"])
            shutil.rmtree(store71.claims_dir)
            with open(store71.claims_dir, "w", encoding="utf-8") as f:
                f.write("not a directory")
            approval71 = setup71["approval"]
            expected71 = _expected_from_approval(approval71)
            run71 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=approval71, expected=expected71,
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store71)
            try:
                run71.main_entry(FakeTransport())
                check("T71", False, "认领写入失败未报错")
            except StageRefused as exc:
                os.unlink(store71.claims_dir)
                os.makedirs(store71.claims_dir)
                run71b = MockScriptRun(FakeTransport(), logger,
                                       mode="wal-restore",
                                       d_marker=make_d_pass_marker(),
                                       e_approval=approval71,
                                       expected=expected71,
                                       now=E_NOW_IN_WINDOW,
                                       trust=_a6_test_trust(),
                                       enforce_trust_root=True,
                                       claim_store=store71)
                res71b = run71b.main_entry(FakeTransport())
                check("T71", "写入失败" in str(exc)
                      and res71b == "entered-but-not-executed",
                      "认领写入失败即停止（%s）；修复后审批仍可认领" % exc)
        finally:
            shutil.rmtree(setup71["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T71", False, "失败：%r" % exc)

    # T72（P0-2）：死进程遗留的过期锁 → 下一运行打破后可正常认领。
    try:
        setup72 = _a6_disk_setup()
        try:
            store72 = DiskClaimStore(setup72["project_dir"])
            stale_owner72 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                             "acquired_at": _iso(E_APPROVED_AT),
                             "lease_expires": _iso(datetime.now(CST)
                                                   - timedelta(seconds=60))}
            with open(store72.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale_owner72, sort_keys=True))
            run72 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=setup72["approval"],
                                  expected=_expected_from_approval(
                                      setup72["approval"]),
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store72)
            res72 = run72.main_entry(FakeTransport())
            check("T72", res72 == "entered-but-not-executed"
                  and store72.read_claim(E_APPROVAL_ID) is not None,
                  "过期锁被打破，认领成功并落盘")
        finally:
            shutil.rmtree(setup72["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T72", False, "失败：%r" % exc)

    # T73（P0-2）：live 锁被占用时，后来者立即拒绝，不打破 live 锁。
    try:
        setup73 = _a6_disk_setup()
        try:
            store73 = DiskClaimStore(setup73["project_dir"])
            holder73 = threading.Event()
            done73 = threading.Event()
            outcome73 = []

            def hold73():
                store73.acquire_lock("S23-RUN-HOLDER")
                holder73.set()
                done73.wait(timeout=10)
                store73.release_lock("S23-RUN-HOLDER")

            t73 = threading.Thread(target=hold73)
            t73.start()
            if not holder73.wait(timeout=10):
                done73.set()
                t73.join(timeout=10)
                check("T73", False, "持有者线程未取得锁")
            else:
                try:
                    store73.acquire_lock(E_RUN_ID)
                    outcome73.append(("acquired", None))
                except StageRefused as exc:
                    outcome73.append(("refused", str(exc)))
                finally:
                    done73.set()
                t73.join(timeout=10)
                lock_still73 = os.path.exists(store73.lock_path)
                check("T73", outcome73 and outcome73[0][0] == "refused"
                      and "占用" in outcome73[0][1] and not lock_still73,
                      "live 锁占用时后来者被拒绝（%s）；持有者释放后锁消失"
                      % (outcome73[0][1] if outcome73 else "无结果"))
        finally:
            shutil.rmtree(setup73["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T73", False, "失败：%r" % exc)

    # T74（P0-2）：认领写完、E 执行前崩溃 → 审批保持已用，新运行拒绝
    # （不二次执行；须双批准重发新审批）。
    try:
        setup74 = _a6_disk_setup()
        try:
            store74 = DiskClaimStore(setup74["project_dir"])
            store74.acquire_lock(E_RUN_ID)
            try:
                store74.claim_approval(E_APPROVAL_ID, E_RUN_ID, E_INSTANCE,
                                       E_NOW_IN_WINDOW)
            finally:
                store74.release_lock(E_RUN_ID)
            run74 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=setup74["approval"],
                                  expected=_expected_from_approval(
                                      setup74["approval"]),
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store74)
            try:
                run74.main_entry(FakeTransport())
                check("T74", False, "认领后崩溃的审批被二次执行")
            except StageRefused as exc:
                check("T74", "认领" in str(exc)
                      and store74.read_claim(E_APPROVAL_ID) is not None,
                      "认领后崩溃：审批保持已用，新运行被拒绝：%s" % exc)
        finally:
            shutil.rmtree(setup74["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T74", False, "失败：%r" % exc)

    # T75（P0-2）：认领写之前崩溃（锁被持有、无认领记录）→ 恢复程序打破
    # 过期锁并清理临时文件后，审批可重新认领。
    # A7 夹具修正：遗留锁的 owner_pid 改为不存在的 999999——旧夹具
    # 用 os.getpid()（存活进程），与“崩溃遗留、持有者已死亡”的题意
    # 矛盾；按 A7 存活核对规则，存活持有者的过期锁不得打破，旧夹具
    # 会使本测试失败。测试意图与断言不变，只改夹具使其真正建模死进程。
    try:
        setup75 = _a6_disk_setup()
        try:
            store75 = DiskClaimStore(setup75["project_dir"])
            store75.acquire_lock(E_RUN_ID)
            stale75 = {"owner_pid": 999999, "run_id": E_RUN_ID,
                       "acquired_at": _iso(E_APPROVED_AT),
                       "lease_expires": _iso(datetime.now(CST)
                                             - timedelta(seconds=60))}
            with open(store75.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale75, sort_keys=True))
            with open(os.path.join(store75.claims_dir,
                                  E_APPROVAL_ID + ".tmp"),
                      "w", encoding="utf-8") as f:
                f.write('{"approval_id": "')
            actions75 = store75.recover()
            run75 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=setup75["approval"],
                                  expected=_expected_from_approval(
                                      setup75["approval"]),
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store75)
            res75 = run75.main_entry(FakeTransport())
            check("T75", "broke-expired-lock" in actions75
                  and any(a75.startswith("removed-tmp:")
                          for a75 in actions75)
                  and res75 == "entered-but-not-executed",
                  "恢复打破过期锁并清理临时文件，审批可重新认领")
        finally:
            shutil.rmtree(setup75["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T75", False, "失败：%r" % exc)

    # T76（P0-2）：锁在整个 E 操作期间保持——执行窗口内后来者取不到锁。
    try:
        setup76 = _a6_disk_setup()
        try:
            store76 = DiskClaimStore(setup76["project_dir"])
            started76 = threading.Event()
            done76 = threading.Event()
            outcome76 = []

            def execute76():
                store76.acquire_lock(E_RUN_ID)
                started76.set()
                time.sleep(2.0)  # 模拟 E 操作执行窗口
                store76.release_lock(E_RUN_ID)
                done76.set()

            t76 = threading.Thread(target=execute76)
            t76.start()
            if not started76.wait(timeout=10):
                done76.set()
                t76.join(timeout=10)
                check("T76", False, "执行线程未取得锁")
            else:
                time.sleep(0.3)  # 确认在执行窗口内
                try:
                    store76.acquire_lock("S23-RUN-OTHER")
                    outcome76.append(("acquired", None))
                    store76.release_lock("S23-RUN-OTHER")
                except StageRefused as exc:
                    outcome76.append(("refused", str(exc)))
                done76.wait(timeout=10)
                t76.join(timeout=10)
                check("T76", outcome76 and outcome76[0][0] == "refused"
                      and "占用" in outcome76[0][1],
                      "E 执行窗口内后来者取不到锁：%s"
                      % (outcome76[0][1] if outcome76 else "无结果"))
        finally:
            shutil.rmtree(setup76["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T76", False, "失败：%r" % exc)

    # T77（P1-1）：双人确认的撤销记录、链完整 → 审批被撤销，E 拒绝。
    try:
        test_sks77 = {"凯哥": (_KAI_TEST_SK, _KAI_TEST_PK),
                      "GT": (_GT_TEST_SK, _GT_TEST_PK)}
        entry77 = make_revocation_entry("GENESIS", E_APPROVAL_ID,
                                        ["凯哥", "GT"], _iso(E_APPROVED_AT),
                                        test_sks77)
        revoked77 = verify_revocation_log([entry77], TEST_PUBLIC_KEYS,
                                          entry77["entry_hash"])
        trust77 = _a6_test_trust()
        trust77.revoked_ids = set(revoked77)
        try:
            verify_e_approval(make_signed_e_approval(), DEFAULT_EXPECTED,
                              E_NOW_IN_WINDOW, trust77)
            check("T77", False, "已撤销审批未被拒绝")
        except StageRefused as exc:
            check("T77", E_APPROVAL_ID in revoked77 and "撤销" in str(exc),
                  "双人撤销记录链完整，审批被撤销即拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T77", False, "失败：%r" % exc)

    # T78（P1-1）：单方签名撤销记录 → 日志验证失败，E 拒绝（fail-closed，
    # 不把“半条撤销”当有效撤销，也不把“日志不可信”当可执行）。
    try:
        canonical78 = _revocation_canonical("GENESIS", E_APPROVAL_ID,
                                            ["凯哥", "GT"],
                                            _iso(E_APPROVED_AT))
        sig_kai78 = _ed25519_signature(canonical78, _KAI_TEST_SK,
                                       _KAI_TEST_PK).hex()
        entry78 = {"prev_hash": "GENESIS", "approval_id": E_APPROVAL_ID,
                   "revoked_by": ["GT", "凯哥"],
                   "revoked_at": _iso(E_APPROVED_AT),
                   "signatures": {"凯哥": sig_kai78},
                   "entry_hash": hashlib.sha256(
                       canonical78 + sig_kai78.encode("utf-8")).hexdigest()}
        try:
            verify_revocation_log([entry78], TEST_PUBLIC_KEYS,
                                  entry78["entry_hash"])
            check("T78", False, "单方签名撤销记录未被拒绝")
        except StageRefused as exc:
            check("T78", "缺少" in str(exc) or "签名" in str(exc),
                  "单方签名撤销记录即拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T78", False, "失败：%r" % exc)

    # T79（P1-1）：删除一条撤销记录 → 断链（prev_hash 与链头均不符），拒绝。
    try:
        test_sks79 = {"凯哥": (_KAI_TEST_SK, _KAI_TEST_PK),
                      "GT": (_GT_TEST_SK, _GT_TEST_PK)}
        e1_79 = make_revocation_entry("GENESIS", "E-APPROVAL-20261201-000",
                                      ["凯哥", "GT"], _iso(E_APPROVED_AT),
                                      test_sks79)
        e2_79 = make_revocation_entry(e1_79["entry_hash"], E_APPROVAL_ID,
                                      ["凯哥", "GT"], _iso(E_APPROVED_AT),
                                      test_sks79)
        try:
            verify_revocation_log([e2_79], TEST_PUBLIC_KEYS,
                                  e2_79["entry_hash"])
            check("T79", False, "删除撤销记录未被拒绝")
        except StageRefused as exc:
            check("T79", "断链" in str(exc) or "链头" in str(exc),
                  "删除一条撤销记录即断链拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T79", False, "失败：%r" % exc)

    # T80（P1-1）：篡改一条撤销记录 → entry_hash 不符，拒绝。
    try:
        test_sks80 = {"凯哥": (_KAI_TEST_SK, _KAI_TEST_PK),
                      "GT": (_GT_TEST_SK, _GT_TEST_PK)}
        e80 = make_revocation_entry("GENESIS", E_APPROVAL_ID,
                                    ["凯哥", "GT"], _iso(E_APPROVED_AT),
                                    test_sks80)
        e80["revoked_at"] = _iso(E_NOW_IN_WINDOW)  # 篡改时间，不重算哈希
        try:
            verify_revocation_log([e80], TEST_PUBLIC_KEYS, e80["entry_hash"])
            check("T80", False, "篡改撤销记录未被拒绝")
        except StageRefused as exc:
            check("T80", "签名" in str(exc) or "哈希" in str(exc),
                  "篡改撤销记录即拒绝：%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T80", False, "失败：%r" % exc)

    # T81（P1-2）：水位文件损坏 → 加载拒绝（fail-closed）。
    try:
        tmp81 = tempfile.mkdtemp(prefix="s23-a6-wm81-")
        try:
            store81 = WatermarkStore(tmp81)
            with open(store81.path, "w", encoding="utf-8") as f:
                f.write("{not json")
            try:
                store81.load()
                check("T81", False, "损坏水位未被拒绝")
            except StageRefused as exc:
                check("T81", "解析" in str(exc), "水位文件损坏即拒绝：%s" % exc)
        finally:
            shutil.rmtree(tmp81, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T81", False, "失败：%r" % exc)

    # T82（P1-2）：水位文件缺失 → 加载拒绝（须双批准重建基线，不猜旧值）。
    try:
        tmp82 = tempfile.mkdtemp(prefix="s23-a6-wm82-")
        try:
            store82 = WatermarkStore(tmp82)
            try:
                store82.load()
                check("T82", False, "缺失水位未被拒绝")
            except StageRefused as exc:
                check("T82", "缺失" in str(exc), "水位文件缺失即拒绝：%s" % exc)
        finally:
            shutil.rmtree(tmp82, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T82", False, "失败：%r" % exc)

    # T83（P1-2）：写水位时崩溃留下的 .tmp → 丢弃后用最后一次好记录。
    try:
        tmp83 = tempfile.mkdtemp(prefix="s23-a6-wm83-")
        try:
            store83 = WatermarkStore(tmp83)
            genesis83 = WatermarkStore.genesis_record(E_APPROVED_AT)
            with open(store83.path, "w", encoding="utf-8") as f:
                f.write(json.dumps(genesis83, sort_keys=True,
                                   ensure_ascii=False))
            with open(store83.tmp_path, "w", encoding="utf-8") as f:
                f.write('{"value_iso": "2026-12-01T22:30:00+08:00", '
                        '"prev_hash": "x"')
            cleaned83 = store83.recover_temp()
            loaded83 = store83.load()
            check("T83", cleaned83 and loaded83 == genesis83
                  and not os.path.exists(store83.tmp_path),
                  "崩溃残留 .tmp 被丢弃，最后一次好水位记录可用")
        finally:
            shutil.rmtree(tmp83, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T83", False, "失败：%r" % exc)

    # T84（P1-2）：水位值被篡改（链哈希不符）→ 加载拒绝。
    try:
        tmp84 = tempfile.mkdtemp(prefix="s23-a6-wm84-")
        try:
            store84 = WatermarkStore(tmp84)
            genesis84 = WatermarkStore.genesis_record(E_APPROVED_AT)
            tampered84 = dict(genesis84)
            tampered84["value_iso"] = _iso(E_NOW_IN_WINDOW)
            with open(store84.path, "w", encoding="utf-8") as f:
                f.write(json.dumps(tampered84, sort_keys=True,
                                   ensure_ascii=False))
            try:
                store84.load()
                check("T84", False, "篡改水位未被拒绝")
            except StageRefused as exc:
                check("T84", "哈希" in str(exc), "水位值篡改即拒绝：%s" % exc)
        finally:
            shutil.rmtree(tmp84, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T84", False, "失败：%r" % exc)

    # T85（P1-3）：D 分支生成 run_id 一次；E 分支只加载 D 的 run_id，
    # 不生成新值；两端 run_id 一致，E 入口全开。
    try:
        counter85 = RunIdCounter()
        trust85 = _a6_test_trust()
        _res_d85, run_d85, disk85 = script_main_dispatch(
            "auth-only", None, counter85, logger)
        _res_e85, run_e85, _none85 = script_main_dispatch(
            "wal-restore", disk85, counter85, logger, trust=trust85)
        check("T85", counter85.count == 1 and run_d85 == run_e85
              and _res_d85 == {"auth": "pass"}
              and _res_e85 == {"e": "entered-but-not-executed"},
              "D 生成 run_id 一次（计数 1）；E 只加载 D 的 run_id，"
              "两端一致，入口全开")
    except Exception as exc:  # noqa: BLE001
        check("T85", False, "失败：%r" % exc)

    # T86（P1-3）：E 分支拿到 run_id 不符的审批 → 拒绝，且生成计数仍为 1
    # （E 没有自己生成一个新 run_id 去“补”不一致）。
    try:
        counter86 = RunIdCounter()
        trust86 = _a6_test_trust()
        _res_d86, run_d86, disk86 = script_main_dispatch(
            "auth-only", None, counter86, logger)
        d_marker86 = json.loads(
            disk86["00-审批与基线/S23认证通过.json"])
        bad_approval86 = make_signed_e_approval(
            d_marker=d_marker86["marker"], run_id="S23-RUN-OTHER")
        try:
            script_main_dispatch("wal-restore", disk86, counter86, logger,
                                 trust=trust86,
                                 approval_override=bad_approval86)
            check("T86", False, "run_id 不符的审批未被拒绝")
        except StageRefused as exc:
            check("T86", counter86.count == 1 and run_d86 != "S23-RUN-OTHER"
                  and ("run_id" in str(exc) or "不一致" in str(exc)),
                  "run_id 不符即拒绝，且 E 未生成新 run_id（计数仍为 1）："
                  "%s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("T86", False, "失败：%r" % exc)


    # T87（P0-1）：锁覆盖整个 E 操作——5 步模拟 E 操作全程持锁；执行
    # 窗口内后来者取不到锁；全部操作完成并收尾后锁才释放。
    try:
        setup87 = _a6_disk_setup()
        try:
            store87 = DiskClaimStore(setup87["project_dir"])
            run87 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=setup87["approval"],
                                  expected=_expected_from_approval(
                                      setup87["approval"]),
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store87)
            phase_started87 = threading.Event()
            contender87 = []

            def phase87(name):
                def _do():
                    phase_started87.set()
                    time.sleep(0.3)
                _do.__name__ = name
                return _do

            def contend87():
                phase_started87.wait(timeout=10)
                try:
                    store87.acquire_lock("S23-RUN-CONTENDER")
                    contender87.append(("acquired", None))
                    store87.release_lock("S23-RUN-CONTENDER")
                except StageRefused as exc:
                    contender87.append(("refused", str(exc)))

            t87 = threading.Thread(target=contend87)
            t87.start()
            res87 = run87.run_stage_e("wal-restore", make_d_pass_marker(),
                                      setup87["approval"],
                                      _expected_from_approval(
                                          setup87["approval"]),
                                      E_NOW_IN_WINDOW,
                                      e_ops=[phase87(n) for n in E_OPERATIONS])
            t87.join(timeout=10)
            check("T87", res87 == "e-executed"
                  and run87.e_op_log == list(E_OPERATIONS)
                  and contender87 and contender87[0][0] == "refused"
                  and not os.path.exists(store87.lock_path)
                  and store87.read_claim(E_APPROVAL_ID) is not None,
                  "5 步 E 操作全程持锁（窗口内后来者被拒绝），操作完成并"
                  "收尾后锁才释放：%s" % (contender87,))
        finally:
            shutil.rmtree(setup87["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T87", False, "失败：%r" % exc)

    # T88（P0-1）：E 操作中途失败 → 立即停止、安全收尾、锁在收尾后释放；
    # 已认领审批保持已用，后续阶段不执行。
    try:
        setup88 = _a6_disk_setup()
        try:
            store88 = DiskClaimStore(setup88["project_dir"])
            run88 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=setup88["approval"],
                                  expected=_expected_from_approval(
                                      setup88["approval"]),
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store88)

            def ok88(name):
                def _do():
                    pass
                _do.__name__ = name
                return _do

            def fail88():
                raise StageRefused("integrity_check 失败（模拟）")
            fail88.__name__ = "integrity_check"
            ops88 = [ok88("wal_checkpoint"), ok88("backup_copy"), fail88,
                     ok88("restore_copy"), ok88("integrity_check")]
            try:
                run88.run_stage_e("wal-restore", make_d_pass_marker(),
                                  setup88["approval"],
                                  _expected_from_approval(
                                      setup88["approval"]),
                                  E_NOW_IN_WINDOW, e_ops=ops88)
                check("T88", False, "失败的 E 操作未停止")
            except StageRefused as exc:
                check("T88", "integrity_check" in str(exc)
                      and run88.e_op_log == ["wal_checkpoint", "backup_copy"]
                      and run88.teardown_log == ["停实例", "恢复配置",
                                                 "正式库对账"]
                      and not os.path.exists(store88.lock_path)
                      and store88.read_claim(E_APPROVAL_ID) is not None,
                      "中途失败即停、收尾三步执行、锁已释放、认领保持已用："
                      "%s" % exc)
        finally:
            shutil.rmtree(setup88["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T88", False, "失败：%r" % exc)

    # T89（P0-1）：两个不同有效审批同时启动 E → 恰一个执行全部 5 步，
    # 另一个在取锁时即被拒绝；共享操作日志只含一个 run_id，不并行操作。
    try:
        setup89 = _a6_disk_setup()
        try:
            store_dir89 = setup89["project_dir"]
            log89 = os.path.join(setup89["base"], "e-ops.log")
            open(log89, "w").close()
            approval_b89 = make_signed_e_approval(
                run_id="S23-RUN-20261201-002",
                approval_id="E-APPROVAL-20261201-002")
            now_iso89 = E_NOW_IN_WINDOW.isoformat()
            q89 = multiprocessing.Queue()
            p89a = multiprocessing.Process(
                target=_race_e_worker,
                args=(store_dir89, setup89["protected_dir"],
                      setup89["digest"], setup89["keys_path"],
                      setup89["approval"], E_RUN_ID, now_iso89, log89, q89))
            p89b = multiprocessing.Process(
                target=_race_e_worker,
                args=(store_dir89, setup89["protected_dir"],
                      setup89["digest"], setup89["keys_path"],
                      approval_b89, "S23-RUN-20261201-002", now_iso89,
                      log89, q89))
            p89a.start()
            p89b.start()
            p89a.join(timeout=30)
            p89b.join(timeout=30)
            outs89 = [q89.get(timeout=10) for _ in range(2)]
            executed89 = [o for o in outs89 if o[0] == "executed"]
            refused89 = [o for o in outs89 if o[0] == "refused"]
            errors89 = [o for o in outs89 if o[0] == "error"]
            lines89 = open(log89, encoding="utf-8").read().splitlines()
            run_ids89 = set(ln.split()[0] for ln in lines89 if ln.split())
            check("T89", len(executed89) == 1 and len(refused89) == 1
                  and not errors89 and len(lines89) == 5
                  and len(run_ids89) == 1
                  and executed89[0][1] in run_ids89
                  and not os.path.exists(os.path.join(store_dir89, "claim.lock")),
                  "双审批并发启动 E：恰 1 执行（%s）、1 拒绝；操作日志 5 行"
                  "只含一个 run_id：%s" % (executed89, outs89))
        finally:
            shutil.rmtree(setup89["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T89", False, "失败：%r" % exc)

    # T90（P0-2）：续租真实调用——短租约（2 秒）+ 长 E 操作（约 3 秒）：
    # 续租线程每 1 秒调用 renew_lease，租约持续延长，锁全程 live，
    # E 操作全部完成；对照：不续租时租约过期后 fencing 复核即失败。
    try:
        setup90 = _a6_disk_setup()
        try:
            store90 = DiskClaimStore(setup90["project_dir"])
            store90.LEASE_SECONDS = 2
            run90 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                  d_marker=make_d_pass_marker(),
                                  e_approval=setup90["approval"],
                                  expected=_expected_from_approval(
                                      setup90["approval"]),
                                  now=E_NOW_IN_WINDOW,
                                  trust=_a6_test_trust(),
                                  enforce_trust_root=True,
                                  claim_store=store90)

            def slow90(name):
                def _do():
                    time.sleep(0.6)
                _do.__name__ = name
                return _do

            res90 = run90.run_stage_e("wal-restore", make_d_pass_marker(),
                                      setup90["approval"],
                                      _expected_from_approval(
                                          setup90["approval"]),
                                      E_NOW_IN_WINDOW,
                                      e_ops=[slow90(n) for n in E_OPERATIONS])
            # 对照：同 store 再取一次短租约、不续租，2.5 秒后复核失败。
            store90.acquire_lock("S23-RUN-CONTROL")
            with open(store90.lock_path, "rb") as f:
                fencing90 = json.loads(f.read().decode("utf-8"))["fencing"]
            time.sleep(2.5)
            try:
                store90._assert_fencing("S23-RUN-CONTROL", fencing90)
                control_failed90 = False
            except StageRefused:
                control_failed90 = True
            store90.release_lock("S23-RUN-CONTROL", fencing90)
            check("T90", res90 == "e-executed"
                  and run90.e_op_log == list(E_OPERATIONS)
                  and store90.renew_count >= 2
                  and control_failed90,
                  "续租线程真实调用（不少于 2 次）、长 E 操作完成；"
                  "不续租时过期复核失败")
        finally:
            shutil.rmtree(setup90["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T90", False, "失败：%r" % exc)

    # T91（P0-2）：租约过期但持有进程仍存活 → 任何人不得打破，取锁拒绝；
    # 持有者仍可正常释放（锁归属未变）。
    try:
        setup91 = _a6_disk_setup()
        try:
            store91 = DiskClaimStore(setup91["project_dir"])
            store91.LEASE_SECONDS = 1
            holder91 = threading.Event()
            done91 = threading.Event()

            def hold91():
                store91.acquire_lock("S23-RUN-HOLDER")
                holder91.set()
                done91.wait(timeout=10)
                store91.release_lock("S23-RUN-HOLDER")

            t91 = threading.Thread(target=hold91)
            t91.start()
            holder91.wait(timeout=10)
            time.sleep(1.5)  # 租约过期，持有线程仍存活
            try:
                store91.acquire_lock(E_RUN_ID)
                outcome91 = ("acquired", None)
                store91.release_lock(E_RUN_ID)
            except StageRefused as exc:
                outcome91 = ("refused", str(exc))
            finally:
                done91.set()
            t91.join(timeout=10)
            check("T91", outcome91[0] == "refused" and "存活" in outcome91[1]
                  and not os.path.exists(store91.lock_path),
                  "租约过期但持有进程存活：后来者被拒绝（%s）；持有者释放后锁消失"
                  % (outcome91[1] if outcome91[1] else "无结果"))
        finally:
            shutil.rmtree(setup91["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T91", False, "失败：%r" % exc)

    # T92（P0-2）：死进程过期锁接管成功，新 fencing = 旧 fencing + 1；
    # 旧进程凭旧 fencing 复核即停、凭旧 fencing 释放即不动。
    try:
        setup92 = _a6_disk_setup()
        try:
            store92 = DiskClaimStore(setup92["project_dir"])
            stale92 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                       "fencing": 5,
                       "acquired_at": _iso(E_APPROVED_AT),
                       "lease_expires": _iso(datetime.now(CST)
                                             - timedelta(seconds=60))}
            with open(store92.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale92, sort_keys=True))
            ok92 = store92.acquire_lock(E_RUN_ID)
            with open(store92.lock_path, "rb") as f:
                cur92 = json.loads(f.read().decode("utf-8"))
            try:
                store92._assert_fencing("S23-RUN-DEAD", 5)
                old_fencing_ok92 = True
            except StageRefused:
                old_fencing_ok92 = False
            released92 = store92.release_lock("S23-RUN-DEAD", fencing=5)
            lock_still92 = os.path.exists(store92.lock_path)
            released_mine92 = store92.release_lock(
                E_RUN_ID, fencing=cur92.get("fencing"))
            check("T92", ok92 and cur92.get("fencing") == 6
                  and not old_fencing_ok92 and not released92 and lock_still92
                  and released_mine92
                  and not os.path.exists(store92.lock_path),
                  "接管 fencing 6（旧 5 + 1）；旧 fencing 复核失败、旧释放不动；"
                  "本运行凭新 fencing 正常释放")
        finally:
            shutil.rmtree(setup92["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T92", False, "失败：%r" % exc)

    # T93（P0-2）：8 个恢复进程同时接管同一过期死锁 → 恰一个成功；
    # 失败者不得删除胜者的新锁（锁文件仍在、归属胜者）。
    try:
        setup93 = _a6_disk_setup()
        try:
            store93 = DiskClaimStore(setup93["project_dir"])
            stale93 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                       "fencing": 3,
                       "acquired_at": _iso(E_APPROVED_AT),
                       "lease_expires": _iso(datetime.now(CST)
                                             - timedelta(seconds=60))}
            with open(store93.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale93, sort_keys=True))
            q93 = multiprocessing.Queue()
            procs93 = [multiprocessing.Process(
                target=_race_takeover_worker,
                args=(setup93["project_dir"], "S23-RUN-TAKE-%d" % i, q93))
                for i in range(1, 9)]
            for p93 in procs93:
                p93.start()
            for p93 in procs93:
                p93.join(timeout=30)
            outs93 = [q93.get(timeout=10) for _ in range(8)]
            acquired93 = [o for o in outs93 if o[0] == "acquired"]
            refused93 = [o for o in outs93 if o[0] == "refused"]
            errors93 = [o for o in outs93 if o[0] == "error"]
            with open(store93.lock_path, "rb") as f:
                cur93 = json.loads(f.read().decode("utf-8"))
            check("T93", len(acquired93) == 1 and len(refused93) == 7
                  and not errors93
                  and cur93.get("run_id") == acquired93[0][1]
                  and cur93.get("fencing") == acquired93[0][2] == 4,
                  "8 进程同时接管：恰 1 成功（fencing %s）、7 拒绝，锁文件完好归属胜者"
                  % (acquired93[0][2] if acquired93 else "无",))
        finally:
            shutil.rmtree(setup93["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T93", False, "失败：%r" % exc)

    # T94（P0-2）：释放锁同时核对 owner_pid、run_id、fencing——任一不符
    # 即不动；三项全符才真正释放。
    try:
        setup94 = _a6_disk_setup()
        try:
            store94 = DiskClaimStore(setup94["project_dir"])
            store94.acquire_lock(E_RUN_ID)
            with open(store94.lock_path, "rb") as f:
                fencing94 = json.loads(f.read().decode("utf-8"))["fencing"]
            wrong_run94 = store94.release_lock("S23-RUN-OTHER", fencing94)
            wrong_fencing94 = store94.release_lock(E_RUN_ID, fencing=999)
            still94 = os.path.exists(store94.lock_path)
            # owner_pid 不符：直接写一个死 pid 的锁文件再试释放。
            stale94 = {"owner_pid": 999999, "run_id": E_RUN_ID,
                       "fencing": fencing94,
                       "acquired_at": _iso(E_APPROVED_AT),
                       "lease_expires": _iso(datetime.now(CST)
                                             + timedelta(seconds=120))}
            with open(store94.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale94, sort_keys=True))
            wrong_pid94 = store94.release_lock(E_RUN_ID, fencing94)
            still94b = os.path.exists(store94.lock_path)
            # 恢复成本运行的锁并正常释放。
            mine94 = {"owner_pid": os.getpid(), "run_id": E_RUN_ID,
                      "fencing": fencing94,
                      "acquired_at": _iso(E_APPROVED_AT),
                      "lease_expires": _iso(datetime.now(CST)
                                            + timedelta(seconds=120))}
            with open(store94.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(mine94, sort_keys=True))
            ok94 = store94.release_lock(E_RUN_ID, fencing94)
            check("T94", not wrong_run94 and not wrong_fencing94 and still94
                  and not wrong_pid94 and still94b and ok94
                  and not os.path.exists(store94.lock_path),
                  "错 run_id / 错 fencing / 错 pid 的释放均不动；三项全符才释放")
        finally:
            shutil.rmtree(setup94["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T94", False, "失败：%r" % exc)

    # T95（P0-2）：SQLite 原子认领——8 个进程同时认领同一审批，恰 1 个
    # 成功；已用镜像与认领记录在同一事务内一致。
    try:
        base95 = tempfile.mkdtemp(prefix="s23-a7-sqlite-")
        try:
            db95 = os.path.join(base95, "claims.db")
            seed95 = SQLiteClaimStore(db95)
            seed95.close()
            q95 = multiprocessing.Queue()
            procs95 = [multiprocessing.Process(
                target=_race_sqlite_worker,
                args=(db95, E_APPROVAL_ID, "S23-RUN-SQL-%d" % i,
                      E_NOW_IN_WINDOW.isoformat(), q95))
                for i in range(1, 9)]
            for p95 in procs95:
                p95.start()
            for p95 in procs95:
                p95.join(timeout=30)
            outs95 = [q95.get(timeout=10) for _ in range(8)]
            claimed95 = [o for o in outs95 if o[0] == "claimed"]
            refused95 = [o for o in outs95 if o[0] == "refused"]
            errors95 = [o for o in outs95 if o[0] == "error"]
            check95 = SQLiteClaimStore(db95)
            try:
                ok95 = (len(claimed95) == 1 and len(refused95) == 7
                        and not errors95 and check95.is_claimed(E_APPROVAL_ID)
                        and check95.consumed_list() == [E_APPROVAL_ID])
            finally:
                check95.close()
            check("T95", ok95,
                  "8 进程 SQLite 认领：恰 1 成功、7 拒绝，认领与已用镜像一致")
        finally:
            shutil.rmtree(base95, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T95", False, "失败：%r" % exc)

    # T96（P1）：删除最新一条历史记录 → 链头与锚点不一致，加载拒绝。
    try:
        base96, wm96 = _a7_wm_setup()
        try:
            wm96.advance(E_NOW_IN_WINDOW)
            wm96.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
            lines96 = open(wm96.history_path, encoding="utf-8").read().splitlines()
            with open(wm96.history_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines96[:-1]) + "\n")
            try:
                wm96.load()
                check("T96", False, "删除最新历史记录后加载未拒绝")
            except StageRefused as exc:
                check("T96", "不一致" in str(exc),
                      "删除最新历史记录即被链头比对发现：%s" % exc)
        finally:
            shutil.rmtree(base96, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T96", False, "失败：%r" % exc)

    # T97（P1）：重算较早时间的有效记录回滚 → 链头与锚点不一致，加载拒绝。
    # 关键对照：伪造链本身哈希自洽（_verify_history 能通过），抓住它的
    # 只是锚点——没有独立锚点，单链回滚是发现不了的。
    try:
        base97, wm97 = _a7_wm_setup()
        try:
            wm97.advance(E_NOW_IN_WINDOW)
            wm97.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
            genesis97 = WatermarkHistory.genesis_record(E_APPROVED_AT)
            rec97 = {"seq": 1, "value_iso": _iso(E_NOW_IN_WINDOW),
                     "prev_hash": genesis97["record_hash"]}
            rec97["record_hash"] = WatermarkHistory._record_hash(
                1, rec97["value_iso"], rec97["prev_hash"])
            WatermarkHistory._verify_history([genesis97, rec97])
            with open(wm97.history_path, "w", encoding="utf-8") as f:
                for r97 in (genesis97, rec97):
                    f.write(json.dumps(r97, sort_keys=True, ensure_ascii=False)
                            + "\n")
            try:
                wm97.load()
                check("T97", False, "重算旧记录回滚后加载未拒绝")
            except StageRefused as exc:
                check("T97", "不一致" in str(exc),
                      "伪造链哈希自洽但锚点仍在 seq 2，回滚被链头比对发现："
                      "%s" % exc)
        finally:
            shutil.rmtree(base97, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T97", False, "失败：%r" % exc)

    # T98（P1）：用旧 .bak 恢复成当前水位 → 链头与锚点不一致，加载拒绝。
    try:
        base98, wm98 = _a7_wm_setup()
        try:
            wm98.advance(E_NOW_IN_WINDOW)
            wm98.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
            # .bak 是第二次推进前刷新的，只到 seq 1；用它覆盖当前历史。
            shutil.copyfile(wm98.backup_path, wm98.history_path)
            try:
                wm98.load()
                check("T98", False, "用旧 .bak 恢复后加载未拒绝")
            except StageRefused as exc:
                check("T98", "不一致" in str(exc),
                      "旧 .bak 冒充当前水位即被锚点比对发现：%s" % exc)
        finally:
            shutil.rmtree(base98, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T98", False, "失败：%r" % exc)

    # T99（P1）：篡改锚点——改链头值与删最新锚点行，两种情形均被拒绝。
    try:
        base99, wm99 = _a7_wm_setup()
        try:
            wm99.advance(E_NOW_IN_WINDOW)
            wm99.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
            # 子情形 A：改锚点最后一行的 head_hash（锚点链哈希不符）。
            lines99 = open(wm99.anchor_path, encoding="utf-8").read().splitlines()
            anc99 = json.loads(lines99[-1])
            anc99["head_hash"] = "0" * 64
            with open(wm99.anchor_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines99[:-1]) + "\n"
                        + json.dumps(anc99, sort_keys=True, ensure_ascii=False)
                        + "\n")
            try:
                wm99.load()
                refused_a99 = False
            except StageRefused:
                refused_a99 = True
            # 子情形 B：恢复锚点、删最新锚点行（锚点链头落后于历史链头）。
            base99b, wm99b = _a7_wm_setup()
            try:
                wm99b.advance(E_NOW_IN_WINDOW)
                wm99b.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
                lines99b = open(wm99b.anchor_path, encoding="utf-8").read().splitlines()
                with open(wm99b.anchor_path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines99b[:-1]) + "\n")
                try:
                    wm99b.load()
                    refused_b99 = False
                except StageRefused:
                    refused_b99 = True
            finally:
                shutil.rmtree(base99b, ignore_errors=True)
            check("T99", refused_a99 and refused_b99,
                  "篡改锚点值与删除最新锚点行均被拒绝")
        finally:
            shutil.rmtree(base99, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T99", False, "失败：%r" % exc)

    # T100（P1）：崩溃恢复——残留 .tmp 清掉；推进中崩溃（历史尾部写一半、
    # .bak 与锚点一致）→ 从 .bak 恢复并通过；过期 .bak → 拒绝回滚。
    try:
        base100, wm100 = _a7_wm_setup()
        try:
            wm100.advance(E_NOW_IN_WINDOW)
            wm100.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
            wm100._refresh_backup()  # 模拟第 3 次推进开始（已刷新 .bak）
            # 模拟推进中崩溃：历史尾部多一行写一半的残行，另留残留 .tmp。
            with open(wm100.history_path, "a", encoding="utf-8") as f:
                f.write('{"seq": 3, "value_iso": "2026-12-01T')
            with open(wm100.tmp_path, "w", encoding="utf-8") as f:
                f.write('{"seq": 3,')
            actions100 = wm100.recover()
            head100, _a100 = wm100.load()
            ok_a100 = ("removed-tmp" in actions100
                       and "restored-from-bak" in actions100
                       and head100["seq"] == 2)
            # 子情形：.bak 过期（链头 seq 1，锚点 seq 2）→ 拒绝回滚。
            base100b, wm100b = _a7_wm_setup()
            try:
                wm100b.advance(E_NOW_IN_WINDOW)
                wm100b.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
                genesis100b = open(wm100b.history_path,
                                   encoding="utf-8").read().splitlines()[0]
                with open(wm100b.history_path, "w", encoding="utf-8") as f:
                    f.write(genesis100b + "\n")
                try:
                    wm100b.recover()
                    refused_b100 = False
                except StageRefused as exc:
                    refused_b100 = ("过期" in str(exc)
                                    or "不可用" in str(exc))
            finally:
                shutil.rmtree(base100b, ignore_errors=True)
            check("T100", ok_a100 and refused_b100,
                  "有效 .bak 恢复成功（链头回到 seq 2）；过期 .bak 拒绝回滚")
        finally:
            shutil.rmtree(base100, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T100", False, "失败：%r" % exc)

    # T101（P1）：推进追加历史与锚点、seq 连续、值严格递增；时间倒退即拒绝。
    try:
        base101, wm101 = _a7_wm_setup()
        try:
            r1 = wm101.advance(E_NOW_IN_WINDOW)
            r2 = wm101.advance(E_NOW_IN_WINDOW + timedelta(hours=1))
            h101, a101 = wm101.load()
            try:
                wm101.advance(E_NOW_IN_WINDOW)  # 时间倒退
                refused101 = False
            except StageRefused:
                refused101 = True
            check("T101", r1["seq"] == 1 and r2["seq"] == 2
                  and h101["seq"] == 2 and a101["seq"] == 2
                  and h101["record_hash"] == a101["head_hash"]
                  and refused101,
                  "推进追加两行、seq 连续、两头一致；时间倒退即拒绝")
        finally:
            shutil.rmtree(base101, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T101", False, "失败：%r" % exc)

    # T102（A9 P0-1 改断言，GT 第七轮规则所迫——不是任务书称的“唯一例外
    # 是 T113”）：E 执行中途锁被他人接管 → 下一步 fencing 复核即停，剩余阶段
    # 不执行；收尾按失锁分支处理：停实例（按 PID）与只读对账执行、恢复配置跳过、
    # 只读对账结论记不可信；原异常仍为 E 阶段 fencing 拒绝；认领保持已用；失锁者
    # 的释放不动别人的锁。A8 旧断言（收尾三步全部执行）与 T113 旧断言是同一设计
    # （失锁后仍恢复配置），GT 第七轮 P0-1 已明确否决该设计；两处偷锁夹具的锁
    # 身份完全相同（owner_pid 999999、run_id S23-RUN-OTHER、fencing 999），
    # 任何“失锁发生在 E 阶段就可恢复配置、发生在收尾才不可”的区分都无依据，
    # 故 T102 断言必须与 T113 同步改写（见修订版调查报告第一节与 A8→A9 Diff）。
    try:
        setup102 = _a6_disk_setup()
        try:
            store102 = DiskClaimStore(setup102["project_dir"])
            run102 = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                                   d_marker=make_d_pass_marker(),
                                   e_approval=setup102["approval"],
                                   expected=_expected_from_approval(
                                       setup102["approval"]),
                                   now=E_NOW_IN_WINDOW,
                                   trust=_a6_test_trust(),
                                   enforce_trust_root=True,
                                   claim_store=store102)

            def steal102():
                # 模拟攻击者/另一恢复进程直接换锁（写权限在手）：换成新 owner。
                with open(store102.lock_path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(
                        {"owner_pid": 999999, "run_id": "S23-RUN-OTHER",
                         "fencing": 999,
                         "acquired_at": _iso(E_NOW_IN_WINDOW),
                         "lease_expires": _iso(datetime.now(CST)
                                               + timedelta(seconds=120))},
                        sort_keys=True))

            def phase1_102():
                steal102()  # 第一阶段执行完后锁被偷走
            phase1_102.__name__ = "wal_checkpoint"

            def phase2_102():
                pass
            phase2_102.__name__ = "backup_copy"
            try:
                run102.run_stage_e("wal-restore", make_d_pass_marker(),
                                   setup102["approval"],
                                   _expected_from_approval(
                                       setup102["approval"]),
                                   E_NOW_IN_WINDOW,
                                   e_ops=[phase1_102, phase2_102])
                check("T102", False, "失锁后仍继续执行 E")
            except StageRefused as exc:
                check("T102", "fencing" in str(exc)
                      and run102.e_op_log == ["wal_checkpoint"]
                      and run102.teardown_log == ["停实例", "正式库对账"]
                      and not run102.config_restored
                      and run102.config_restore_skipped
                      and run102.teardown_lost_lock
                      and run102.teardown_baseline_untrusted
                      and store102.read_claim(E_APPROVAL_ID) is not None
                      and os.path.exists(store102.lock_path),
                      "失锁后下一步即停、剩余阶段未执行；收尾失锁分支：停实例"
                      "与只读对账执行、恢复配置跳过、对账结论不可信；认领保持"
                      "已用、释放未动别人的锁：%s" % exc)
        finally:
            shutil.rmtree(setup102["base"], ignore_errors=True)

    except Exception as exc:  # noqa: BLE001
        check("T102", False, "失败：%r" % exc)
    # ---- A8 新增测试 T103–T122（GT 第六轮 P0/P1）----
    def _a8_make_run(setup, **kw):
        """A8 测试脚手架：标准 MockScriptRun（wal-restore，强制信任根）。"""
        kw.setdefault("d_marker", make_d_pass_marker())
        kw.setdefault("e_approval", setup["approval"])
        kw.setdefault("expected", _expected_from_approval(setup["approval"]))
        kw.setdefault("now", E_NOW_IN_WINDOW)
        kw.setdefault("trust", _a6_test_trust())
        kw.setdefault("enforce_trust_root", True)
        return MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                             **kw)

    def _a8_ok_op(name):
        def _do():
            pass
        _do.__name__ = name
        return _do

    def _a8_slow_op(name, seconds=0.6):
        def _do():
            time.sleep(seconds)
        _do.__name__ = name
        return _do

    def _a8_e_args(setup):
        return ("wal-restore", make_d_pass_marker(), setup["approval"],
                _expected_from_approval(setup["approval"]), E_NOW_IN_WINDOW)

    # T103（A8 P0-1）：成功路径必须执行安全收尾——5 步全部成功后，
    # teardown_log 须为三步，锁在收尾后释放。A7 缺口：try 内 return 绕过
    # else 收尾，成功路径 teardown_log 为空。
    try:
        setup103 = _a6_disk_setup()
        try:
            store103 = DiskClaimStore(setup103["project_dir"])
            run103 = _a8_make_run(setup103, claim_store=store103)
            res103 = run103.run_stage_e(*_a8_e_args(setup103),
                                        e_ops=[_a8_ok_op(n)
                                               for n in E_OPERATIONS])
            check("T103", res103 == "e-executed"
                  and run103.e_op_log == list(E_OPERATIONS)
                  and run103.teardown_log == ["停实例", "恢复配置",
                                             "正式库对账"]
                  and not os.path.exists(store103.lock_path)
                  and store103.read_claim(E_APPROVAL_ID) is not None,
                  "成功路径收尾三步全部执行、锁已释放：%s"
                  % (run103.teardown_log,))
        finally:
            shutil.rmtree(setup103["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T103", False, "失败：%r" % exc)

    # T104（A8 P0-1）：收尾先于释放——记录 _safe_teardown 与 release_lock
    # 的调用顺序，须为 teardown 在前、release 在后。
    try:
        setup104 = _a6_disk_setup()
        try:
            store104 = DiskClaimStore(setup104["project_dir"])
            run104 = _a8_make_run(setup104, claim_store=store104)
            order104 = []
            orig_td104 = run104._safe_teardown

            def td104():
                order104.append("teardown")
                return orig_td104()
            run104._safe_teardown = td104
            orig_rel104 = store104.release_lock

            def rel104(rid, fencing=None):
                order104.append("release")
                return orig_rel104(rid, fencing)
            store104.release_lock = rel104
            res104 = run104.run_stage_e(*_a8_e_args(setup104),
                                        e_ops=[_a8_ok_op(n)
                                               for n in E_OPERATIONS])
            check("T104", res104 == "e-executed"
                  and order104 == ["teardown", "release"],
                  "收尾先于释放：%s" % (order104,))
        finally:
            shutil.rmtree(setup104["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T104", False, "失败：%r" % exc)

    # T105（A8 P0-1）：每一步失败都必须观察到安全收尾——5 个位置逐个
    # 注入 StageRefused，收尾三步每次都执行、锁每次都释放。
    try:
        ok105 = True
        detail105 = []
        for pos105 in range(len(E_OPERATIONS)):
            setup105 = _a6_disk_setup()
            try:
                store105 = DiskClaimStore(setup105["project_dir"])
                run105 = _a8_make_run(setup105, claim_store=store105)
                ops105 = []
                for idx105, name105 in enumerate(E_OPERATIONS):
                    if idx105 == pos105:
                        def fail105():
                            raise StageRefused("步骤失败（模拟）")
                        fail105.__name__ = name105
                        ops105.append(fail105)
                    else:
                        ops105.append(_a8_ok_op(name105))
                try:
                    run105.run_stage_e(*_a8_e_args(setup105), e_ops=ops105)
                    ok105 = False
                    detail105.append("位置 %d 未停止" % pos105)
                except StageRefused:
                    good105 = (run105.e_op_log == list(E_OPERATIONS[:pos105])
                               and run105.teardown_log == ["停实例", "恢复配置",
                                                         "正式库对账"]
                               and not os.path.exists(store105.lock_path))
                    if not good105:
                        ok105 = False
                        detail105.append("位置 %d 收尾/释放异常" % pos105)
            finally:
                shutil.rmtree(setup105["base"], ignore_errors=True)
        check("T105", ok105,
              "5 个失败位置均收尾并释放：%s" % ("；".join(detail105) or "全部通过"))
    except Exception as exc:  # noqa: BLE001
        check("T105", False, "失败：%r" % exc)

    # T106（A8 P0-1）：普通 RuntimeError 也必须进入收尾——原异常类型
    # 保留（不被转成 StageRefused），收尾三步执行、锁释放。
    try:
        setup106 = _a6_disk_setup()
        try:
            store106 = DiskClaimStore(setup106["project_dir"])
            run106 = _a8_make_run(setup106, claim_store=store106)

            def boom106():
                raise RuntimeError("磁盘写失败（模拟普通异常）")
            boom106.__name__ = "backup_copy"
            ops106 = [_a8_ok_op(n) for n in E_OPERATIONS]
            ops106[1] = boom106
            try:
                run106.run_stage_e(*_a8_e_args(setup106), e_ops=ops106)
                check("T106", False, "RuntimeError 未抛出")
            except RuntimeError as exc:
                check("T106", "磁盘写失败" in str(exc)
                      and run106.e_op_log == ["wal_checkpoint"]
                      and run106.teardown_log == ["停实例", "恢复配置",
                                                 "正式库对账"]
                      and not os.path.exists(store106.lock_path),
                      "普通异常进收尾、原类型保留、锁已释放：%s" % exc)
            except StageRefused as exc:
                check("T106", False, "普通异常被错转成 StageRefused：%s" % exc)
        finally:
            shutil.rmtree(setup106["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T106", False, "失败：%r" % exc)

    # T107（A8 P0-1）：收尾失败时不能返回成功——5 步全部成功但正式库
    # 对账失败，run_stage_e 须以收尾失败拒绝，不返回 "e-executed"。
    try:
        setup107 = _a6_disk_setup()
        try:
            store107 = DiskClaimStore(setup107["project_dir"])
            run107 = _a8_make_run(setup107, claim_store=store107,
                                  fail_baseline=True)
            try:
                res107 = run107.run_stage_e(
                    *_a8_e_args(setup107),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T107", False, "收尾失败却返回成功：%s" % (res107,))
            except StageRefused as exc:
                check("T107", "收尾失败" in str(exc)
                      and run107.e_op_log == list(E_OPERATIONS)
                      and run107.teardown_log == ["停实例", "恢复配置"]
                      and not os.path.exists(store107.lock_path),
                      "收尾失败即拒绝、操作已执行但不报成功、锁已释放：%s"
                      % exc)
        finally:
            shutil.rmtree(setup107["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T107", False, "失败：%r" % exc)

    # T108（A8 P0-1）：收尾失败不掩盖原异常——E 操作失败且收尾也失败，
    # 抛出的须是原异常（integrity_check），收尾失败记入 teardown_errors。
    try:
        setup108 = _a6_disk_setup()
        try:
            store108 = DiskClaimStore(setup108["project_dir"])
            run108 = _a8_make_run(setup108, claim_store=store108,
                                  fail_baseline=True)

            def fail108():
                raise StageRefused("integrity_check 失败（模拟）")
            fail108.__name__ = "integrity_check"
            ops108 = [_a8_ok_op(n) for n in E_OPERATIONS]
            ops108[3] = fail108
            try:
                run108.run_stage_e(*_a8_e_args(setup108), e_ops=ops108)
                check("T108", False, "失败的 E 操作未停止")
            except StageRefused as exc:
                check("T108", "integrity_check" in str(exc)
                      and run108.teardown_errors
                      and "正式库对账失败" in "；".join(run108.teardown_errors)
                      and not os.path.exists(store108.lock_path),
                      "原异常保留、收尾失败已记录、锁已释放：%s" % exc)
        finally:
            shutil.rmtree(setup108["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T108", False, "失败：%r" % exc)

    # T109（A8 P0-2）：取锁后读 fencing 失败不得遗留活动锁——注入读失败，
    # 锁文件须被统一 finally 释放，run 拒绝且 lock_left_unreleased 为假。
    try:
        setup109 = _a6_disk_setup()
        try:
            store109 = DiskClaimStore(setup109["project_dir"])
            run109 = _a8_make_run(setup109, claim_store=store109)

            def bad_fencing109(rid):
                raise StageRefused("注入：读 fencing 失败")
            run109._read_lock_fencing = bad_fencing109
            try:
                run109.run_stage_e(*_a8_e_args(setup109),
                                   e_ops=[_a8_ok_op(n)
                                          for n in E_OPERATIONS])
                check("T109", False, "读 fencing 失败未拒绝")
            except StageRefused as exc:
                check("T109", "读 fencing 失败" in str(exc)
                      and not os.path.exists(store109.lock_path)
                      and not run109.lock_left_unreleased,
                      "初始化失败即统一清理、无遗留锁：%s" % exc)
        finally:
            shutil.rmtree(setup109["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T109", False, "失败：%r" % exc)

    # T110（A8 P0-2）：取锁后续租线程启动失败不得遗留活动锁。
    try:
        setup110 = _a6_disk_setup()
        try:
            store110 = DiskClaimStore(setup110["project_dir"])
            run110 = _a8_make_run(setup110, claim_store=store110)

            def bad_start110(rid, interval=None):
                raise StageRefused("注入：续租线程启动失败")
            store110.start_renewal = bad_start110
            try:
                run110.run_stage_e(*_a8_e_args(setup110),
                                   e_ops=[_a8_ok_op(n)
                                          for n in E_OPERATIONS])
                check("T110", False, "续租启动失败未拒绝")
            except StageRefused as exc:
                check("T110", "续租线程启动失败" in str(exc)
                      and not os.path.exists(store110.lock_path)
                      and not run110.lock_left_unreleased,
                      "初始化失败即统一清理、无遗留锁：%s" % exc)
        finally:
            shutil.rmtree(setup110["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T110", False, "失败：%r" % exc)

    # T111（A8 P0-3）：续租线程内普通异常须由主线程检查上报——续租写盘
    # 报 OSError，run_stage_e 须以“续租线程异常”拒绝，不报成功，锁释放。
    try:
        setup111 = _a6_disk_setup()
        try:
            store111 = DiskClaimStore(setup111["project_dir"])
            store111.LEASE_SECONDS = 120
            store111.renew_interval = 0.5
            run111 = _a8_make_run(setup111, claim_store=store111)

            def bad_renew111(rid):
                raise OSError("注入：续租写盘失败")
            store111.renew_lease = bad_renew111
            try:
                res111 = run111.run_stage_e(
                    *_a8_e_args(setup111),
                    e_ops=[_a8_slow_op(n) for n in E_OPERATIONS])
                check("T111", False, "续租线程异常未上报，返回：%s" % (res111,))
            except StageRefused as exc:
                check("T111", "续租线程异常" in str(exc)
                      and run111.e_op_log == list(E_OPERATIONS)
                      and not os.path.exists(store111.lock_path),
                      "线程异常由主线程上报、不报成功、锁已释放：%s" % exc)
        finally:
            shutil.rmtree(setup111["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T111", False, "失败：%r" % exc)

    # T112（A8 P0-3）：续租线程卡在文件写入阶段——join 超时后线程仍存活，
    # 不得释放锁、不报告成功；钩子放开后线程退出，方可人工释放。
    try:
        setup112 = _a6_disk_setup()
        try:
            store112 = DiskClaimStore(setup112["project_dir"])
            store112.LEASE_SECONDS = 120
            store112.renew_interval = 0.5
            store112.STOP_TIMEOUT = 1
            stuck112 = threading.Event()

            def hook112():
                stuck112.wait(timeout=30)
            store112._renew_write_hook = hook112
            run112 = _a8_make_run(setup112, claim_store=store112)
            phase112 = {}
            try:
                run112.run_stage_e(
                    *_a8_e_args(setup112),
                    e_ops=[_a8_slow_op(n) for n in E_OPERATIONS])
                phase112["raised"] = False
            except StageRefused as exc:
                phase112["raised"] = True
                phase112["msg"] = str(exc)
                phase112["alive"] = (run112.last_renewer is not None
                                     and run112.last_renewer.is_alive())
                phase112["left"] = run112.lock_left_unreleased
                phase112["locked"] = os.path.exists(store112.lock_path)
            stuck112.set()
            if run112.last_renewer is not None:
                run112.last_renewer.join(timeout=10)
            dead112 = (run112.last_renewer is None
                       or not run112.last_renewer.is_alive())
            released112 = store112.release_lock(E_RUN_ID)
            check("T112", phase112.get("raised")
                  and "续租线程未退出" in phase112.get("msg", "")
                  and phase112.get("alive") and phase112.get("left")
                  and phase112.get("locked") and dead112 and released112
                  and not os.path.exists(store112.lock_path),
                  "线程卡住即不释放锁、不报成功；放开后退出、可人工释放")
        finally:
            shutil.rmtree(setup112["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T112", False, "失败：%r" % exc)

    # T113（A9 P0-1 改断言，GT 第七轮明确否决 A8 取舍）：收尾期间锁被他人换走，
    # 释放须不动别人的锁并记录；A8 旧断言（E 本身已成功仍报告成功、仅记
    # lock_release_failed）已被 GT 明确否决——新断言：结果为拒绝/须人工恢复、
    # 他人锁完好、恢复配置未执行、只读对账已执行但记为不可信。场景本体保留。
    try:
        setup113 = _a6_disk_setup()
        try:
            store113 = DiskClaimStore(setup113["project_dir"])
            run113 = _a8_make_run(setup113, claim_store=store113)
            orig_td113 = run113._safe_teardown

            def steal_td113():
                with open(store113.lock_path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(
                        {"owner_pid": 999999, "run_id": "S23-RUN-OTHER",
                         "fencing": 999,
                         "acquired_at": _iso(E_NOW_IN_WINDOW),
                         "lease_expires": _iso(datetime.now(CST)
                                               + timedelta(seconds=120))},
                        sort_keys=True))
                return orig_td113()
            run113._safe_teardown = steal_td113
            try:
                run113.run_stage_e(
                    *_a8_e_args(setup113),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T113", False, "收尾期间失锁仍报告成功")
            except StageRefused as exc:
                with open(store113.lock_path, "rb") as f:
                    owner113 = json.loads(f.read().decode("utf-8"))
                check("T113", "人工恢复" in str(exc)
                      and run113.lock_release_failed
                      and run113.teardown_lost_lock
                      and run113.instance_stopped
                      and not run113.config_restored
                      and run113.config_restore_skipped
                      and run113.teardown_baseline_untrusted
                      and run113.teardown_log == ["停实例", "正式库对账"]
                      and owner113.get("run_id") == "S23-RUN-OTHER"
                      and owner113.get("fencing") == 999,
                      "收尾失锁即拒绝并报人工恢复：恢复配置未执行、只读对账"
                      "不可信、他人锁完好：%s" % exc)
        finally:
            shutil.rmtree(setup113["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T113", False, "失败：%r" % exc)

    # T114（A8 P0-4）：续租与接管在两个关键时刻同步屏障会合后竞争——
    # 锁已过期、持有者被误判死亡（模拟 Windows 下 OpenProcess 误判），
    # 两者同时进入临界区；恰一个获胜，锁文件始终一致，败者不覆盖胜者。
    try:
        setup114 = _a6_disk_setup()
        try:
            store114 = DiskClaimStore(setup114["project_dir"])
            store114.LEASE_SECONDS = 2
            store114.acquire_lock(E_RUN_ID)
            time.sleep(2.5)  # 租约过期
            # 误判死亡：本进程明明存活，模拟一次错误的存活判定。
            store114._holder_alive = lambda pid: False
            barrier114 = threading.Barrier(2)
            store114._pre_replace_barrier = barrier114
            results114 = {}

            def renew114():
                try:
                    f114 = store114.renew_lease(E_RUN_ID)
                    results114["renew"] = ("ok", f114)
                except StageRefused as exc:
                    results114["renew"] = ("refused", str(exc))
                except Exception as exc:  # noqa: BLE001
                    results114["renew"] = ("error", repr(exc))

            def takeover114():
                try:
                    ok114 = store114.acquire_lock("S23-RUN-TAKEOVER")
                    results114["takeover"] = ("ok" if ok114 else "refused",
                                              None)
                except StageRefused as exc:
                    results114["takeover"] = ("refused", str(exc))
                except Exception as exc:  # noqa: BLE001
                    results114["takeover"] = ("error", repr(exc))

            t114a = threading.Thread(target=renew114)
            t114b = threading.Thread(target=takeover114)
            t114a.start()
            t114b.start()
            t114a.join(timeout=30)
            t114b.join(timeout=30)
            with open(store114.lock_path, "rb") as f:
                owner114 = json.loads(f.read().decode("utf-8"))
            wins114 = [k for k, v in results114.items() if v[0] == "ok"]
            consistent114 = (
                (owner114.get("run_id") == E_RUN_ID
                 and owner114.get("fencing") == 1 and "renew" in wins114)
                or (owner114.get("run_id") == "S23-RUN-TAKEOVER"
                    and owner114.get("fencing") == 2
                    and "takeover" in wins114))
            check("T114", len(wins114) == 1 and len(results114) == 2
                  and not any(v[0] == "error"
                              for v in results114.values())
                  and consistent114
                  and not os.path.exists(store114.mutex_path),
                  "屏障同步竞争：恰 1 获胜（%s），锁一致（%s），互斥锁无残留"
                  % (wins114, owner114))
        finally:
            shutil.rmtree(setup114["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T114", False, "失败：%r" % exc)

    # T115（A8 P0-4）：旧持有者不得替换新持有者的锁——锁已被接管换新
    # （fencing 2、新 run_id），旧 run_id 调 renew_lease 须拒绝，锁不变。
    try:
        setup115 = _a6_disk_setup()
        try:
            store115 = DiskClaimStore(setup115["project_dir"])
            store115.LEASE_SECONDS = 2
            store115.acquire_lock(E_RUN_ID)
            time.sleep(2.5)  # 租约过期
            store115._holder_alive = lambda pid: False
            ok115 = store115.acquire_lock("S23-RUN-NEW")
            with open(store115.lock_path, "rb") as f:
                before115 = json.loads(f.read().decode("utf-8"))
            try:
                store115.renew_lease(E_RUN_ID)
                check("T115", False, "旧持有者覆盖了新锁")
            except StageRefused as exc:
                with open(store115.lock_path, "rb") as f:
                    after115 = json.loads(f.read().decode("utf-8"))
                check("T115", ok115 and before115.get("fencing") == 2
                      and after115 == before115
                      and "锁不属于本运行" in str(exc),
                      "旧续租被拒绝、新锁原样保留")
        finally:
            shutil.rmtree(setup115["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T115", False, "失败：%r" % exc)

    # T116（A8 P0-4）：续租前后都验证 fencing——两次续租后 fencing 不变，
    # 每步前复核通过，租约延长。
    try:
        setup116 = _a6_disk_setup()
        try:
            store116 = DiskClaimStore(setup116["project_dir"])
            store116.acquire_lock(E_RUN_ID)
            with open(store116.lock_path, "rb") as f:
                first116 = json.loads(f.read().decode("utf-8"))
            f116a = store116.renew_lease(E_RUN_ID)
            store116._assert_fencing(E_RUN_ID, f116a)
            f116b = store116.renew_lease(E_RUN_ID)
            store116._assert_fencing(E_RUN_ID, f116b)
            with open(store116.lock_path, "rb") as f:
                last116 = json.loads(f.read().decode("utf-8"))
            check("T116", f116a == 1 and f116b == 1
                  and last116.get("fencing") == 1
                  and last116.get("lease_expires")
                  > first116.get("lease_expires"),
                  "续租不改 fencing、复核通过、租约延长")
        finally:
            shutil.rmtree(setup116["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T116", False, "失败：%r" % exc)

    # T117（A8 P1-1）：水位历史链接入 E 主流程——E 成功后历史链推进
    # 一个 seq，锚点与链头一致，事后 load() 全链通过。
    try:
        setup117 = _a6_disk_setup()
        base117, wm117 = _a7_wm_setup()
        try:
            store117 = DiskClaimStore(setup117["project_dir"])
            run117 = _a8_make_run(setup117, claim_store=store117,
                                  watermark_history=wm117)
            res117 = run117.run_stage_e(
                *_a8_e_args(setup117),
                e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
            head117, anchor117 = wm117.load()
            check("T117", res117 == "e-executed"
                  and head117["seq"] == 1
                  and head117["value_iso"] == _iso(E_NOW_IN_WINDOW)
                  and anchor117["head_hash"] == head117["record_hash"]
                  and run117.e_op_log == list(E_OPERATIONS),
                  "历史链接入主流程：E 成功推进 seq=1，双链头一致")
        finally:
            shutil.rmtree(setup117["base"], ignore_errors=True)
            shutil.rmtree(base117, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T117", False, "失败：%r" % exc)

    # T118（A8 P1-1）：历史文件回滚时 E 不执行——删最新一条历史记录，
    # load() 拒绝，E 操作计数为零，审批未被认领。
    try:
        setup118 = _a6_disk_setup()
        base118, wm118 = _a7_wm_setup()
        try:
            wm118.advance(E_NOW_IN_WINDOW)  # seq 1
            lines118 = open(wm118.history_path,
                            encoding="utf-8").read().splitlines()
            with open(wm118.history_path, "w", encoding="utf-8") as f:
                f.write(lines118[0] + "\n")
            store118 = DiskClaimStore(setup118["project_dir"])
            run118 = _a8_make_run(setup118, claim_store=store118,
                                  watermark_history=wm118)
            try:
                run118.run_stage_e(
                    *_a8_e_args(setup118),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T118", False, "历史回滚仍执行了 E")
            except StageRefused as exc:
                check("T118", ("不一致" in str(exc) or "回滚" in str(exc))
                      and all(v == 0 for v in run118.counters.values())
                      and run118.e_op_log == []
                      and store118.read_claim(E_APPROVAL_ID) is None,
                      "历史回滚即拒绝、E 计数为零、审批未认领：%s" % exc)
        finally:
            shutil.rmtree(setup118["base"], ignore_errors=True)
            shutil.rmtree(base118, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T118", False, "失败：%r" % exc)

    # T119（A8 P1-1）：锚点回滚时 E 不执行——删最新一条锚点行，
    # load() 拒绝，E 操作计数为零，审批未被认领。
    try:
        setup119 = _a6_disk_setup()
        base119, wm119 = _a7_wm_setup()
        try:
            wm119.advance(E_NOW_IN_WINDOW)  # seq 1
            lines119 = open(wm119.anchor_path,
                            encoding="utf-8").read().splitlines()
            with open(wm119.anchor_path, "w", encoding="utf-8") as f:
                f.write(lines119[0] + "\n")
            store119 = DiskClaimStore(setup119["project_dir"])
            run119 = _a8_make_run(setup119, claim_store=store119,
                                  watermark_history=wm119)
            try:
                run119.run_stage_e(
                    *_a8_e_args(setup119),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T119", False, "锚点回滚仍执行了 E")
            except StageRefused as exc:
                check("T119", ("不一致" in str(exc) or "回滚" in str(exc))
                      and all(v == 0 for v in run119.counters.values())
                      and run119.e_op_log == []
                      and store119.read_claim(E_APPROVAL_ID) is None,
                      "锚点回滚即拒绝、E 计数为零、审批未认领：%s" % exc)
        finally:
            shutil.rmtree(setup119["base"], ignore_errors=True)
            shutil.rmtree(base119, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T119", False, "失败：%r" % exc)

    # T120（A8 P1-1）：历史与锚点同时回滚到一致旧状态——两头核对通过，
    # 但 .bak 链头更新，load() 须拒绝，E 操作计数为零。
    try:
        setup120 = _a6_disk_setup()
        base120, wm120 = _a7_wm_setup()
        try:
            wm120.advance(E_APPROVED_AT + timedelta(minutes=10))  # seq 1
            wm120.advance(E_NOW_IN_WINDOW)  # seq 2，.bak 为 seq 1 历史
            for path120 in (wm120.history_path, wm120.anchor_path):
                lines120 = open(path120,
                                encoding="utf-8").read().splitlines()
                with open(path120, "w", encoding="utf-8") as f:
                    f.write(lines120[0] + "\n")
            store120 = DiskClaimStore(setup120["project_dir"])
            run120 = _a8_make_run(setup120, claim_store=store120,
                                  watermark_history=wm120)
            try:
                run120.run_stage_e(
                    *_a8_e_args(setup120),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T120", False, "同时回滚仍执行了 E")
            except StageRefused as exc:
                check("T120", "同时回滚" in str(exc)
                      and all(v == 0 for v in run120.counters.values())
                      and run120.e_op_log == []
                      and store120.read_claim(E_APPROVAL_ID) is None,
                      "同时回滚被 .bak 交叉核对拒绝、E 计数为零：%s" % exc)
        finally:
            shutil.rmtree(setup120["base"], ignore_errors=True)
            shutil.rmtree(base120, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T120", False, "失败：%r" % exc)

    # T121（A8 P1-1）：意向清理读删竞态——清理判断陈旧后、删除前，另一
    # 进程新建了意向；清理须核对身份后放弃，新意向完好。无干扰时陈旧
    # 意向正常删除。
    try:
        setup121 = _a6_disk_setup()
        try:
            store121 = DiskClaimStore(setup121["project_dir"])
            intent_path121 = store121.lock_path + ".takeover"
            stale121 = {"old_digest": "abc", "owner_pid": 999999,
                        "run_id": "S23-RUN-OLD", "fencing": 1,
                        "at": _iso(E_APPROVED_AT - timedelta(hours=1))}
            with open(intent_path121, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale121, sort_keys=True))
            fresh121 = {"old_digest": "def", "owner_pid": os.getpid(),
                        "run_id": "S23-RUN-NEW", "fencing": 2,
                        "at": _iso(datetime.now(CST))}

            def hook121():
                with open(intent_path121, "w", encoding="utf-8") as f:
                    f.write(json.dumps(fresh121, sort_keys=True))
            store121._intent_cleanup_hook = hook121
            store121._cleanup_stale_intent()
            kept121 = os.path.exists(intent_path121)
            cur121 = (store121._read_intent(intent_path121)
                      if kept121 else None)
            # 无干扰时陈旧意向正常删除。
            store121._intent_cleanup_hook = None
            with open(intent_path121, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale121, sort_keys=True))
            store121._cleanup_stale_intent()
            gone121 = not os.path.exists(intent_path121)
            check("T121", kept121 and cur121 is not None
                  and cur121.get("run_id") == "S23-RUN-NEW"
                  and gone121,
                  "有干扰时新意向完好、无干扰时陈旧意向删除")
        finally:
            shutil.rmtree(setup121["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T121", False, "失败：%r" % exc)

    # T122（A8 P1-2）：存活判定只经过平台适配器——全文件仅一处进程探活
    # 调用（_platform_alive 内），其余代码只调 _holder_alive；适配器
    # 本身行为正确（活进程真、死进程假、非法 pid 假）。
    try:
        path122 = os.path.abspath(__file__)
        if not os.path.exists(path122):
            path122 = os.path.join(os.getcwd(),
                                   "s23_stageA8_simulation.py")
        src122 = open(path122, encoding="utf-8").read()
        # 只数本测试之前的生产代码（本测试自身的字面量不计入）。
        head122 = src122.split("# T122")[0]
        kills122 = [ln for ln in head122.splitlines() if "os.kill(" in ln]
        check("T122", len(kills122) == 1
              and "os.kill(pid, 0)" in kills122[0]
              and DiskClaimStore._holder_alive(os.getpid()) is True
              and DiskClaimStore._holder_alive(999999) is False
              and DiskClaimStore._holder_alive("nope") is False
              and DiskClaimStore._holder_alive(-1) is False,
              "进程探活调用点唯一（_platform_alive），适配器行为正确")
    except Exception as exc:  # noqa: BLE001
        check("T122", False, "失败：%r" % exc)

    # ---- A9 新增测试 T123–T138（GT 第七轮 P0/P1）----
    def _a9_drain(queue, count, timeout=15):
        """按顺序取 count 条子进程消息（超时即抛，供外层记 FAIL）。"""
        out = []
        for _ in range(count):
            out.append(queue.get(timeout=timeout))
        return out

    def _a9_join(proc, timeout=10):
        """等子进程退出；超时仍存活即 terminate 兜底，不留僵尸进程。"""
        proc.join(timeout=timeout)
        if proc.is_alive():
            proc.terminate()
            proc.join(timeout=5)

    def _a9_lock_owner(store):
        """读锁文件当前归属（供断言）。"""
        with open(store.lock_path, "rb") as f:
            return json.loads(f.read().decode("utf-8"))

    # T123（A9 P0-1）：锁在收尾第 1 步与第 2 步之间被偷——第 2 步恢复配置
    # 被跳过、第 3 步只读对账执行但记不可信、最终拒绝并报人工恢复、他人锁完好。
    try:
        setup123 = _a6_disk_setup()
        try:
            store123 = DiskClaimStore(setup123["project_dir"])
            run123 = _a8_make_run(setup123, claim_store=store123)
            stolen123 = {"done": False}

            def hook123(step):
                if step == "恢复配置" and not stolen123["done"]:
                    stolen123["done"] = True
                    _a9_steal_lock_file(setup123["project_dir"],
                                        "S23-RUN-OTHER", 999)
            run123._teardown_step_hook = hook123
            try:
                run123.run_stage_e(
                    *_a8_e_args(setup123),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T123", False, "收尾第 2 步前失锁仍报告成功")
            except StageRefused as exc:
                owner123 = _a9_lock_owner(store123)
                check("T123", "人工恢复" in str(exc)
                      and run123.teardown_lost_lock
                      and run123.teardown_lock_lost_at == "恢复配置"
                      and run123.instance_stopped
                      and not run123.config_restored
                      and run123.config_restore_skipped
                      and run123.teardown_baseline_untrusted
                      and run123.teardown_log == ["停实例", "正式库对账"]
                      and run123.lock_release_failed
                      and owner123.get("run_id") == "S23-RUN-OTHER"
                      and owner123.get("fencing") == 999,
                      "步间失锁：恢复配置跳过、只读对账不可信、拒绝并报人工恢复、他人锁完好")
        finally:
            shutil.rmtree(setup123["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T123", False, "失败：%r" % exc)

    # T124（A9 P0-1）：锁在 E 五步完成、收尾开始前已被偷——收尾只执行按 PID
    # 停本实例 + 只读对账，恢复配置不执行，最终拒绝。
    try:
        setup124 = _a6_disk_setup()
        try:
            store124 = DiskClaimStore(setup124["project_dir"])
            run124 = _a8_make_run(setup124, claim_store=store124)

            def steal_op124():
                _a9_steal_lock_file(setup124["project_dir"],
                                    "S23-RUN-OTHER", 999)
            steal_op124.__name__ = E_OPERATIONS[4]
            ops124 = [_a8_ok_op(n) for n in E_OPERATIONS[:4]]
            ops124.append(steal_op124)
            try:
                run124.run_stage_e(*_a8_e_args(setup124), e_ops=ops124)
                check("T124", False, "收尾开始前失锁仍报告成功")
            except StageRefused as exc:
                owner124 = _a9_lock_owner(store124)
                check("T124", "人工恢复" in str(exc)
                      and run124.e_op_log == list(E_OPERATIONS)
                      and run124.teardown_lost_lock
                      and run124.teardown_lock_lost_at == "停实例"
                      and run124.instance_stopped
                      and not run124.config_restored
                      and run124.teardown_baseline_untrusted
                      and run124.teardown_log == ["停实例", "正式库对账"]
                      and run124.lock_release_failed
                      and owner124.get("run_id") == "S23-RUN-OTHER"
                      and owner124.get("fencing") == 999,
                      "收尾前失锁：停实例与只读对账执行、恢复配置跳过、拒绝并报人工恢复")
        finally:
            shutil.rmtree(setup124["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T124", False, "失败：%r" % exc)

    # T125（A9 P0-1）：锁在恢复配置执行中途被偷（钩子）——其后步骤按失锁
    # 分支处理，配置写操作恰好只发生一次且不覆盖新持有者的值。
    try:
        setup125 = _a6_disk_setup()
        try:
            store125 = DiskClaimStore(setup125["project_dir"])
            config_path125 = os.path.join(setup125["project_dir"],
                                          "auth_config.json")
            with open(config_path125, "w", encoding="utf-8") as f:
                f.write("ORIGINAL")
            run125 = _a8_make_run(setup125, claim_store=store125,
                                  config_path=config_path125)
            hook_writes125 = {"n": 0}

            def hook125():
                _a9_steal_lock_file(setup125["project_dir"],
                                    "S23-RUN-OTHER", 999)
                with open(config_path125, "w", encoding="utf-8") as f:
                    f.write("NEW-HOLDER")
                hook_writes125["n"] += 1
            run125._restore_config_hook = hook125
            try:
                run125.run_stage_e(
                    *_a8_e_args(setup125),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T125", False, "恢复配置中途失锁仍报告成功")
            except StageRefused as exc:
                owner125 = _a9_lock_owner(store125)
                with open(config_path125, encoding="utf-8") as f:
                    config125 = f.read()
                check("T125", "人工恢复" in str(exc)
                      and run125.teardown_lost_lock
                      and run125.teardown_lock_lost_at == "恢复配置（执行中）"
                      and not run125.config_restored
                      and run125.config_restore_skipped
                      and run125.config_restore_writes == 0
                      and hook_writes125["n"] == 1
                      and config125 == "NEW-HOLDER"
                      and run125.teardown_baseline_untrusted
                      and run125.teardown_log == ["停实例", "正式库对账"]
                      and run125.lock_release_failed
                      and owner125.get("run_id") == "S23-RUN-OTHER"
                      and owner125.get("fencing") == 999,
                      "中途失锁：恢复配置写操作 0 次、新持有者配置值未被改写、拒绝并报人工恢复")
        finally:
            shutil.rmtree(setup125["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T125", False, "失败：%r" % exc)

    # T126（A9 P0-1 回归）：全程未失锁——三步全部执行且最终成功（保证正常
    # 路径不被新逻辑破坏）。
    try:
        setup126 = _a6_disk_setup()
        try:
            store126 = DiskClaimStore(setup126["project_dir"])
            run126 = _a8_make_run(setup126, claim_store=store126)
            res126 = run126.run_stage_e(
                *_a8_e_args(setup126),
                e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
            check("T126", res126 == "e-executed"
                  and run126.teardown_log == ["停实例", "恢复配置",
                                             "正式库对账"]
                  and run126.config_restored
                  and run126.baseline_checked
                  and not run126.teardown_lost_lock
                  and not run126.teardown_baseline_untrusted
                  and not run126.config_restore_skipped
                  and not run126.lock_release_failed
                  and not os.path.exists(store126.lock_path),
                  "未失锁回归：三步全部执行、最终成功、锁已释放")
        finally:
            shutil.rmtree(setup126["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T126", False, "失败：%r" % exc)

    # T127（A9 P0-1/P0-3 跨进程）：真实子进程在收尾中途偷锁，父进程收尾
    # 按失锁分支处理（恢复配置跳过、只读对账不可信、拒绝并报人工恢复）。
    try:
        setup127 = _a6_disk_setup()
        ctx127 = multiprocessing.get_context("fork")
        go127 = ctx127.Event()
        q127 = ctx127.Queue()
        proc127 = ctx127.Process(
            target=_a9_teardown_stealer_worker,
            args=(setup127["project_dir"], go127, q127))
        proc127.start()
        try:
            store127 = DiskClaimStore(setup127["project_dir"])
            run127 = _a8_make_run(setup127, claim_store=store127)
            stolen127 = {"done": False, "msg": None}

            def hook127(step):
                if step == "恢复配置" and not stolen127["done"]:
                    stolen127["done"] = True
                    go127.set()
                    try:
                        stolen127["msg"] = q127.get(timeout=10)
                    except Exception:  # noqa: BLE001
                        stolen127["msg"] = None
            run127._teardown_step_hook = hook127
            try:
                run127.run_stage_e(
                    *_a8_e_args(setup127),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T127", False, "跨进程收尾失锁仍报告成功")
            except StageRefused as exc:
                owner127 = _a9_lock_owner(store127)
                check("T127", "人工恢复" in str(exc)
                      and stolen127["msg"] is not None
                      and stolen127["msg"][0] == "stolen"
                      and run127.teardown_lost_lock
                      and run127.teardown_lock_lost_at == "恢复配置"
                      and run127.instance_stopped
                      and not run127.config_restored
                      and run127.teardown_baseline_untrusted
                      and run127.teardown_log == ["停实例", "正式库对账"]
                      and run127.lock_release_failed
                      and owner127.get("run_id") == "S23-RUN-OTHER"
                      and owner127.get("fencing") == 999
                      and owner127.get("owner_pid") == proc127.pid,
                      "跨进程偷锁：恢复配置跳过、只读对账不可信、拒绝并报人工恢复、他人锁完好")
        finally:
            _a9_join(proc127)
            shutil.rmtree(setup127["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T127", False, "失败：%r" % exc)

    # T128（A9 P0-2）：4 个真实子进程同时回收同一个过期且持有者已死的
    # 互斥锁——恰 1 个成功取得并进入临界区，其余失败且无人删掉胜者的锁。
    try:
        setup128 = _a6_disk_setup()
        ctx128 = multiprocessing.get_context("fork")
        store128 = DiskClaimStore(setup128["project_dir"])
        stale128 = {"owner_pid": 999999, "nonce": "a9-stale-mutex",
                    "at": _iso(datetime.now(CST) - timedelta(seconds=30))}
        with open(store128.mutex_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(stale128, sort_keys=True))
        barrier128 = ctx128.Barrier(4)
        q128 = ctx128.Queue()
        rel128 = ctx128.Event()
        procs128 = [ctx128.Process(
            target=_a9_mutex_race_worker,
            args=(setup128["project_dir"], barrier128, q128, rel128))
            for _ in range(4)]
        for p in procs128:
            p.start()
        try:
            first128 = _a9_drain(q128, 4, timeout=15)
            acquired128 = [m for m in first128 if m[0] == "acquired"]
            refused128 = [m for m in first128 if m[0] == "refused"]
            ok128 = (len(acquired128) == 1 and len(refused128) == 3)
            winner128 = acquired128[0][1] if ok128 else None
            if ok128:
                with open(store128.mutex_path, "rb") as f:
                    holder128 = json.loads(f.read().decode("utf-8"))
                ok128 = (holder128.get("nonce") == acquired128[0][2]
                         and holder128.get("owner_pid") == winner128)
                rel128.set()
                released128 = q128.get(timeout=15)
                ok128 = (ok128 and released128[0] == "released"
                         and released128[1] == winner128
                         and released128[2] is True
                         and not os.path.exists(store128.mutex_path))
            check("T128", ok128,
                  "4 进程同抢过期互斥锁：恰 1 获胜（pid=%s），其余 3 拒绝、胜者锁完好、释放后无残留"
                  % (winner128,))
        finally:
            rel128.set()
            for p in procs128:
                _a9_join(p)
            shutil.rmtree(setup128["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T128", False, "失败：%r" % exc)

    # T129（A9 P0-2）：A 读旧锁判过期、B 同时读旧锁；A 先回收建新锁，B 再按
    # 旧读数删——B 的删除必须失败，A 的新锁完好；B 随后重试，只能等待或超时
    # 拒绝，不得进入临界区。
    try:
        setup129 = _a6_disk_setup()
        try:
            store129 = DiskClaimStore(setup129["project_dir"])
            old129 = {"owner_pid": 999999, "nonce": "a9-old-nonce",
                      "at": _iso(datetime.now(CST) - timedelta(seconds=30))}
            with open(store129.mutex_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(old129, sort_keys=True))
            with open(store129.mutex_path, "rb") as f:
                read_a129 = json.loads(f.read().decode("utf-8"))
            with open(store129.mutex_path, "rb") as f:
                read_b129 = json.loads(f.read().decode("utf-8"))
            recycled129 = store129._mutex_unlink_if_identity(
                read_a129["nonce"], read_a129["owner_pid"], read_a129["at"])
            token_a129 = store129._mutex_acquire(timeout=5.0)
            deleted_by_b129 = store129._mutex_unlink_if_identity(
                read_b129["nonce"], read_b129["owner_pid"], read_b129["at"])
            with open(store129.mutex_path, "rb") as f:
                cur129 = json.loads(f.read().decode("utf-8"))
            try:
                store129._mutex_acquire(timeout=1.0)
                retry129 = "entered"
            except StageRefused:
                retry129 = "refused"
            released129 = store129._mutex_release(token_a129)
            check("T129", recycled129 is True
                  and deleted_by_b129 is False
                  and cur129.get("nonce") == token_a129
                  and cur129.get("owner_pid") == os.getpid()
                  and retry129 == "refused"
                  and released129 is True
                  and not os.path.exists(store129.mutex_path),
                  "旧读数删除失败、新锁完好、重试超时拒绝、释放后无残留")
        finally:
            shutil.rmtree(setup129["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T129", False, "失败：%r" % exc)

    # T130（A9 P0-2）：释放竞态——进程按旧读数释放时文件已被替换，释放
    # 返回 False、他人锁完好。
    try:
        setup130 = _a6_disk_setup()
        try:
            store130 = DiskClaimStore(setup130["project_dir"])
            token130 = store130._mutex_acquire(timeout=5.0)
            other130 = {"owner_pid": 999999, "nonce": "a9-other-nonce",
                        "at": _iso(datetime.now(CST) - timedelta(seconds=30))}
            with open(store130.mutex_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(other130, sort_keys=True))
            released130 = store130._mutex_release(token130)
            with open(store130.mutex_path, "rb") as f:
                cur130 = json.loads(f.read().decode("utf-8"))
            check("T130", released130 is False
                  and cur130.get("nonce") == "a9-other-nonce"
                  and cur130.get("owner_pid") == 999999,
                  "按旧读数释放返回 False、他人锁完好")
            store130._mutex_unlink_if_identity(
                "a9-other-nonce", 999999, other130["at"])
        finally:
            shutil.rmtree(setup130["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T130", False, "失败：%r" % exc)

    # T131（A9 P0-2）：持有者崩溃恢复——子进程持互斥锁后被 SIGKILL，锁文件
    # 残留；父进程判定持有者死亡 + 过期后经身份核验删除路径成功回收，
    # 互斥锁文件不成为永久死锁来源；另测持有者存活但锁过期时不得打破。
    try:
        setup131 = _a6_disk_setup()
        ctx131 = multiprocessing.get_context("fork")
        q131 = ctx131.Queue()
        die131 = ctx131.Event()
        proc131 = ctx131.Process(
            target=_a9_mutex_holder_worker,
            args=(setup131["project_dir"], q131, die131))
        proc131.start()
        try:
            store131 = DiskClaimStore(setup131["project_dir"])
            msg131 = q131.get(timeout=15)
            held131 = (msg131[0] == "acquired")
            with open(store131.mutex_path, "rb") as f:
                holder131 = json.loads(f.read().decode("utf-8"))
            holder131["at"] = _iso(datetime.now(CST)
                                   - timedelta(seconds=30))
            with open(store131.mutex_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(holder131, sort_keys=True))
            try:
                store131._mutex_acquire(timeout=2.0)
                live_refused131 = False
            except StageRefused:
                live_refused131 = True
            os.kill(proc131.pid, signal.SIGKILL)
            proc131.join(timeout=10)
            dead131 = not proc131.is_alive()
            token131 = store131._mutex_acquire(timeout=5.0)
            released131 = store131._mutex_release(token131)
            check("T131", held131 and live_refused131 and dead131
                  and token131 is not None and released131 is True
                  and not os.path.exists(store131.mutex_path),
                  "存活过期不打破、崩溃后经身份核验回收成功、释放后无残留")
        finally:
            _a9_join(proc131)
            shutil.rmtree(setup131["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T131", False, "失败：%r" % exc)

    # T132（A9 P0-3 跨进程）：两个独立工作进程同时续租与接管（屏障会合）——
    # 恰 1 个获胜，锁文件一致，败者不覆盖胜者。
    try:
        setup132 = _a6_disk_setup()
        ctx132 = multiprocessing.get_context("fork")
        barrier132 = ctx132.Barrier(2)
        go132 = ctx132.Event()
        q132 = ctx132.Queue()
        owner132 = ctx132.Process(
            target=_a9_renew_takeover_owner_worker,
            args=(setup132["project_dir"], barrier132, go132, q132, E_RUN_ID))
        taker132 = ctx132.Process(
            target=_a9_renew_takeover_taker_worker,
            args=(setup132["project_dir"], barrier132, go132, q132,
                  "S23-RUN-TAKEOVER"))
        owner132.start()
        taker132.start()
        try:
            ready132 = _a9_drain(q132, 2, timeout=15)
            ok_ready132 = ("owner-acquired" in [m[0] for m in ready132]
                           and "takeover-ready" in [m[0] for m in ready132])
            time.sleep(2.5)  # 租约过期（LEASE_SECONDS=2）
            go132.set()
            results132 = _a9_drain(q132, 2, timeout=15)
            wins132 = [m for m in results132
                       if m[0] in ("renew-ok", "takeover-ok")]
            with open(os.path.join(setup132["project_dir"], "claim.lock"),
                      "rb") as f:
                owner132f = json.loads(f.read().decode("utf-8"))
            consistent132 = (
                (len(wins132) == 1 and wins132[0][0] == "renew-ok"
                 and owner132f.get("run_id") == E_RUN_ID
                 and owner132f.get("fencing") == 1)
                or (len(wins132) == 1 and wins132[0][0] == "takeover-ok"
                    and owner132f.get("run_id") == "S23-RUN-TAKEOVER"
                    and owner132f.get("fencing") == 2))
            store132 = DiskClaimStore(setup132["project_dir"])
            check("T132", ok_ready132 and consistent132
                  and not os.path.exists(store132.mutex_path),
                  "屏障同步续租与接管：恰 1 获胜（%s），锁一致（%s），互斥锁无残留"
                  % ([m[0] for m in wins132], owner132f))
        finally:
            _a9_join(owner132)
            _a9_join(taker132)
            shutil.rmtree(setup132["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T132", False, "失败：%r" % exc)

    # T133（A9 P0-3 跨进程）：多个进程同时回收过期互斥锁，回收后紧接着的
    # 续租/接管仍只能有一方进入 E 临界区（与 T128 互补：T128 测回收本身，
    # T133 测回收后紧接着的 E 进入）。
    try:
        setup133 = _a6_disk_setup()
        ctx133 = multiprocessing.get_context("fork")
        store133 = DiskClaimStore(setup133["project_dir"])
        store133.LEASE_SECONDS = 2
        expired133 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                      "fencing": 1,
                      "acquired_at": _iso(datetime.now(CST)
                                          - timedelta(seconds=30)),
                      "lease_expires": _iso(datetime.now(CST)
                                            - timedelta(seconds=10))}
        with open(store133.lock_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(expired133, sort_keys=True))
        stale133 = {"owner_pid": 999999, "nonce": "a9-stale-mutex",
                    "at": _iso(datetime.now(CST) - timedelta(seconds=30))}
        with open(store133.mutex_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(stale133, sort_keys=True))
        barrier133 = ctx133.Barrier(4)
        q133 = ctx133.Queue()
        procs133 = [ctx133.Process(
            target=_a9_reclaim_enter_worker,
            args=(setup133["project_dir"], barrier133, q133, i))
            for i in range(4)]
        for p in procs133:
            p.start()
        try:
            all133 = _a9_drain(q133, 8, timeout=20)
            e_wins133 = [m for m in all133 if m[0] == "e-ok"]
            e_refused133 = [m for m in all133 if m[0] == "e-refused"]
            mutex_ok133 = [m for m in all133 if m[0] == "mutex"]
            with open(store133.lock_path, "rb") as f:
                owner133f = json.loads(f.read().decode("utf-8"))
            check("T133", len(e_wins133) == 1 and len(e_refused133) == 3
                  and len(mutex_ok133) == 4
                  and all(m[2] is True for m in mutex_ok133)
                  and owner133f.get("fencing") == 2
                  and owner133f.get("run_id") == e_wins133[0][2]
                  and not os.path.exists(store133.mutex_path),
                  "回收后 E 进入：恰 1 获胜（%s），其余 3 拒绝，锁归属胜者、互斥锁无残留"
                  % ([m[2] for m in e_wins133],))
        finally:
            for p in procs133:
                _a9_join(p)
            shutil.rmtree(setup133["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T133", False, "失败：%r" % exc)

    # T134（A9 P0-3 跨进程）：持有者崩溃时的互斥锁恢复——子进程持认领锁后
    # 被 SIGKILL，父进程恢复（E 层认领/锁的恢复链路；与 T131 互斥锁层互补）。
    try:
        setup134 = _a6_disk_setup()
        ctx134 = multiprocessing.get_context("fork")
        q134 = ctx134.Queue()
        proc134 = ctx134.Process(
            target=_a9_crash_holder_worker,
            args=(setup134["project_dir"], q134))
        proc134.start()
        try:
            msg134 = q134.get(timeout=15)
            locked134 = (msg134[0] == "locked")
            proc134.join(timeout=10)
            dead134 = not proc134.is_alive()
            time.sleep(2.5)  # 租约过期（LEASE_SECONDS=2）
            store134 = DiskClaimStore(setup134["project_dir"])
            store134.LEASE_SECONDS = 2
            ok134 = store134.acquire_lock("S23-RUN-RECOVER")
            with open(store134.lock_path, "rb") as f:
                owner134 = json.loads(f.read().decode("utf-8"))
            check("T134", locked134 and dead134 and ok134
                  and owner134.get("run_id") == "S23-RUN-RECOVER"
                  and owner134.get("fencing") == 2
                  and not os.path.exists(store134.mutex_path),
                  "崩溃持有者恢复：父进程接管成功、新 fencing=2、互斥锁无残留")
        finally:
            _a9_join(proc134)
            shutil.rmtree(setup134["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T134", False, "失败：%r" % exc)

    # T135（A9 P0-3 跨进程）：互斥锁释放失败后的恢复——释放返回 False 后，
    # 进程如实上报、锁留待人工恢复；随后持有者死亡 + 过期，另一进程可经
    # 回收路径重新取得，不永久死锁。
    try:
        setup135 = _a6_disk_setup()
        ctx135 = multiprocessing.get_context("fork")
        acq135 = ctx135.Event()
        go135 = ctx135.Event()
        q135 = ctx135.Queue()
        proc135 = ctx135.Process(
            target=_a9_release_race_worker,
            args=(setup135["project_dir"], acq135, go135, q135))
        proc135.start()
        try:
            store135 = DiskClaimStore(setup135["project_dir"])
            msg135 = q135.get(timeout=15)
            got135 = (msg135[0] == "acquired")
            other135 = {"owner_pid": 999999, "nonce": "a9-other-nonce",
                        "at": _iso(datetime.now(CST) - timedelta(seconds=30))}
            with open(store135.mutex_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(other135, sort_keys=True))
            go135.set()
            rel135 = q135.get(timeout=15)
            with open(store135.mutex_path, "rb") as f:
                cur135 = json.loads(f.read().decode("utf-8"))
            token135 = store135._mutex_acquire(timeout=5.0)
            released135 = store135._mutex_release(token135)
            check("T135", got135 and rel135[0] == "release"
                  and rel135[2] is False
                  and cur135.get("nonce") == "a9-other-nonce"
                  and token135 is not None and released135 is True
                  and not os.path.exists(store135.mutex_path),
                  "释放失败如实上报 False、他人锁完好、随后可回收重取、不永久死锁")
        finally:
            go135.set()
            _a9_join(proc135)
            shutil.rmtree(setup135["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T135", False, "失败：%r" % exc)

    # T136（A9 P0-3 进程级）：旧持有者不得覆盖新锁——锁被接管换新后，旧
    # run_id 的进程调 renew_lease 须拒绝，锁不变（T115 的进程级版本）。
    # 接管方先行（旧持有者续租前等 1 秒）：本测试测的是“接管后旧续租被拒绝”，
    # 真正的续租/接管同时竞争由 T132 覆盖。
    try:
        setup136 = _a6_disk_setup()
        ctx136 = multiprocessing.get_context("fork")
        barrier136 = ctx136.Barrier(2)
        go136 = ctx136.Event()
        q136 = ctx136.Queue()
        owner136 = ctx136.Process(
            target=_a9_renew_takeover_owner_worker,
            args=(setup136["project_dir"], barrier136, go136, q136, E_RUN_ID,
                  1.0))
        taker136 = ctx136.Process(
            target=_a9_renew_takeover_taker_worker,
            args=(setup136["project_dir"], barrier136, go136, q136,
                  "S23-RUN-NEW"))
        owner136.start()
        taker136.start()
        try:
            ready136 = _a9_drain(q136, 2, timeout=15)
            ok_ready136 = ("owner-acquired" in [m[0] for m in ready136]
                           and "takeover-ready" in [m[0] for m in ready136])
            time.sleep(2.5)  # 租约过期（LEASE_SECONDS=2）
            go136.set()
            results136 = _a9_drain(q136, 2, timeout=15)
            kinds136 = [m[0] for m in results136]
            renew_msg136 = [m for m in results136
                            if m[0] == "renew-refused"]
            with open(os.path.join(setup136["project_dir"], "claim.lock"),
                      "rb") as f:
                owner136f = json.loads(f.read().decode("utf-8"))
            store136 = DiskClaimStore(setup136["project_dir"])
            check("T136", ok_ready136
                  and "takeover-ok" in kinds136
                  and len(renew_msg136) == 1
                  and "锁不属于本运行" in renew_msg136[0][2]
                  and owner136f.get("run_id") == "S23-RUN-NEW"
                  and owner136f.get("fencing") == 2
                  and not os.path.exists(store136.mutex_path),
                  "接管后旧续租被拒绝、新锁原样保留")
        finally:
            _a9_join(owner136)
            _a9_join(taker136)
            shutil.rmtree(setup136["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T136", False, "失败：%r" % exc)

    # T137（A9 P1-1）：.bak 三重回滚边界——历史、锚点、.bak 同时回滚到恰好
    # 等于 .bak 的状态时，load() 按设计无法检出；测试断言的是“边界行为与
    # 文档一致”（如实披露、防护责任在锚点目录 ACL），不是“边界不存在”。
    try:
        base137, wm137 = _a7_wm_setup()
        try:
            wm137.advance(E_APPROVED_AT + timedelta(minutes=10))  # seq 1
            wm137.advance(E_NOW_IN_WINDOW)  # seq 2，.bak 为 seq 1 历史
            for path137 in (wm137.history_path, wm137.anchor_path):
                lines137 = open(path137, encoding="utf-8").read().splitlines()
                with open(path137, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines137[:2]) + "\n")
            bak137 = wm137._read_jsonl(wm137.backup_path, "时间水位备份")
            head137, anchor137 = wm137.load()
            check("T137", head137["seq"] == 1
                  and anchor137["seq"] == 1
                  and bak137[-1]["seq"] == 1
                  and head137["record_hash"] == anchor137["head_hash"],
                  "三重回滚到 .bak 状态：load() 按设计无法检出（seq=1 与 .bak 一致），边界已如实披露、防护责任在锚点目录 ACL")
        finally:
            shutil.rmtree(base137, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T137", False, "失败：%r" % exc)

    # T138（A9 P1-1）：锚点不可写时推进拒绝——锚点路径不可写（本容器以
    # root 运行，chmod 只读位拦不住 root，故以目录占位确定性建模“锚点
    # 不可写”），advance() 在写锚点失败时拒绝且不产生半推进的历史记录。
    try:
        base138, wm138 = _a7_wm_setup()
        try:
            before138 = open(wm138.history_path,
                             encoding="utf-8").read()
            os.unlink(wm138.anchor_path)
            os.mkdir(wm138.anchor_path)
            try:
                wm138.advance(E_NOW_IN_WINDOW)
                check("T138", False, "锚点不可写仍推进了水位")
            except StageRefused as exc:
                after138 = open(wm138.history_path,
                                encoding="utf-8").read()
                check("T138", "锚点不可写" in str(exc)
                      and after138 == before138,
                      "锚点不可写即拒绝、历史文件无半推进：%s" % exc)
        finally:
            shutil.rmtree(base138, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T138", False, "失败：%r" % exc)

    # ---- A10 新增测试 T139–T142（GT 第八轮 P0-1/P0-2）----

    # T139（A10 P0-1）：第二进程获取锁失败——第一进程（真实子进程）正常
    # 执行期间，第二进程 acquire_lock 失败；第二进程不得执行任何收尾写
    # 操作（配置写入 0 次、teardown_log 为空、状态 never-acquired），且
    # 不得干扰第一进程（第一进程成功、配置恢复恰好 1 次、最终值为 ORIGINAL）。
    # 另断言 fail-closed：第二进程 fencing 为 None 时 _check_teardown_fencing()
    # 必须返回 False（A9 的默认 True 已改写）。
    try:
        setup139 = _a6_disk_setup()
        ctx139 = multiprocessing.get_context("fork")
        q139 = ctx139.Queue()
        config_path139 = os.path.join(setup139["project_dir"],
                                      "auth_config.json")
        with open(config_path139, "w", encoding="utf-8") as f:
            f.write("ORIGINAL")
        p1 = ctx139.Process(target=_a10_p1_worker,
                            args=(setup139["project_dir"], config_path139,
                                  q139))
        p1.start()
        try:
            # 等第一进程真正持锁（锁文件出现）再让第二进程尝试进入。
            deadline139 = time.monotonic() + 15
            while not os.path.exists(os.path.join(
                    setup139["project_dir"], "claim.lock")):
                if time.monotonic() > deadline139:
                    break
                time.sleep(0.05)
            store139 = DiskClaimStore(setup139["project_dir"])
            run139 = _a8_make_run(setup139, claim_store=store139,
                                  config_path=config_path139)
            try:
                run139.run_stage_e(*_a8_e_args(setup139),
                                   e_ops=[_a8_ok_op(n)
                                          for n in E_OPERATIONS])
                check("T139", False, "第二进程获取锁失败未拒绝")
            except StageRefused as exc:
                _a9_join(p1, timeout=20)
                msgs139 = _a9_drain(q139, 2, timeout=15)
                with open(config_path139, encoding="utf-8") as f:
                    config139 = f.read()
                done139 = [m for m in msgs139 if m[0] == "p1-done"]
                check("T139", "认领锁被占用" in str(exc)
                      and run139.teardown_state == "never-acquired"
                      and run139.teardown_log == []
                      and run139.config_restore_writes == 0
                      and not run139.config_restored
                      and not run139.instance_stopped
                      and run139._check_teardown_fencing() is False
                      and len(done139) == 1
                      and done139[0][2] == "e-executed"
                      and done139[0][3] == 1
                      and config139 == "ORIGINAL"
                      and not os.path.exists(store139.lock_path),
                      "第二进程 0 写操作、不干扰第一进程（第一进程成功、配置 1 次 ORIGINAL）")
        finally:
            _a9_join(p1, timeout=10)
            shutil.rmtree(setup139["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T139", False, "失败：%r" % exc)

    # T140（A10 P0-1）：取锁后初始化失败——受限收尾：恢复配置跳过（写操作
    # 0 次）、停实例与只读对账可执行、锁已释放、无遗留；状态
    # acquired-init-failed。两子情形：(a) 读 fencing 失败（fencing 未知，
    # fail-closed 走失锁分支）；(b) 续租线程启动失败（fencing 已知）。
    # T109/T110 只断言无遗留锁，本测试补上写操作断言（GT 第八轮要求）。
    try:
        ok140 = True
        detail140 = []
        for label140, inject140 in (("读 fencing", "fencing"),
                                    ("续租启动", "renewal")):
            setup140 = _a6_disk_setup()
            try:
                store140 = DiskClaimStore(setup140["project_dir"])
                config_path140 = os.path.join(setup140["project_dir"],
                                              "auth_config.json")
                with open(config_path140, "w", encoding="utf-8") as f:
                    f.write("ORIGINAL")
                run140 = _a8_make_run(setup140, claim_store=store140,
                                      config_path=config_path140)
                if inject140 == "fencing":
                    def bad_fencing140(rid):
                        raise StageRefused("注入：读 fencing 失败")
                    run140._read_lock_fencing = bad_fencing140
                else:
                    def bad_start140(rid, interval=None):
                        raise StageRefused("注入：续租线程启动失败")
                    store140.start_renewal = bad_start140
                try:
                    run140.run_stage_e(*_a8_e_args(setup140),
                                       e_ops=[_a8_ok_op(n)
                                              for n in E_OPERATIONS])
                    ok140 = False
                    detail140.append("%s：初始化失败未拒绝" % label140)
                except StageRefused as exc:
                    with open(config_path140, encoding="utf-8") as f:
                        config140 = f.read()
                    sub_ok140 = (
                        run140.teardown_state == "acquired-init-failed"
                        and run140.config_restore_writes == 0
                        and run140.config_restore_skipped
                        and not run140.config_restored
                        and run140.teardown_log == ["停实例", "正式库对账"]
                        and not os.path.exists(store140.lock_path)
                        and not run140.lock_left_unreleased
                        and config140 == "ORIGINAL")
                    if inject140 == "fencing":
                        sub_ok140 = (sub_ok140
                                     and run140.teardown_lost_lock
                                     and run140.teardown_baseline_untrusted
                                     and "读 fencing 失败" in str(exc))
                    else:
                        sub_ok140 = (sub_ok140
                                     and not run140.teardown_lost_lock
                                     and "续租线程启动失败" in str(exc))
                    if not sub_ok140:
                        ok140 = False
                        detail140.append(
                            "%s：受限收尾断言失败（state=%s，writes=%d，"
                            "log=%s，lost=%s）"
                            % (label140, run140.teardown_state,
                               run140.config_restore_writes,
                               run140.teardown_log,
                               run140.teardown_lost_lock))
            finally:
                shutil.rmtree(setup140["base"], ignore_errors=True)
        check("T140", ok140,
              "取锁后初始化失败受限收尾：" + "; ".join(detail140)
              if detail140 else
              "取锁后初始化失败：两子情形均受限收尾、0 写操作、锁已释放")
    except Exception as exc:  # noqa: BLE001
        check("T140", False, "失败：%r" % exc)

    # T141（A10 P0-2）：检查通过后、os.replace 前发生接管——确定性制造：
    # _restore_config_after_check_hook 在首次 fencing 复核通过后、写临时
    # 文件前偷锁并写 NEW-HOLDER；替换前再复核必须发现失锁、丢弃临时文件、
    # 拒绝替换，新持有者配置不得被覆盖。不得用 sleep/随机竞争代替。
    try:
        setup141 = _a6_disk_setup()
        try:
            store141 = DiskClaimStore(setup141["project_dir"])
            config_path141 = os.path.join(setup141["project_dir"],
                                          "auth_config.json")
            with open(config_path141, "w", encoding="utf-8") as f:
                f.write("ORIGINAL")
            run141 = _a8_make_run(setup141, claim_store=store141,
                                  config_path=config_path141)

            def hook141():
                _a9_steal_lock_file(setup141["project_dir"],
                                    "S23-RUN-OTHER", 999)
                with open(config_path141, "w", encoding="utf-8") as f:
                    f.write("NEW-HOLDER")
            run141._restore_config_after_check_hook = hook141
            try:
                run141.run_stage_e(
                    *_a8_e_args(setup141),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T141", False, "检查后接管仍报告成功")
            except StageRefused as exc:
                with open(config_path141, encoding="utf-8") as f:
                    config141 = f.read()
                owner141 = _a9_lock_owner(store141)
                check("T141", "人工恢复" in str(exc)
                      and run141.teardown_lost_lock
                      and run141.teardown_lock_lost_at == "恢复配置（执行中）"
                      and not run141.config_restored
                      and run141.config_restore_skipped
                      and run141.config_restore_writes == 0
                      and config141 == "NEW-HOLDER"
                      and run141.teardown_baseline_untrusted
                      and run141.teardown_log == ["停实例", "正式库对账"]
                      and run141.lock_release_failed
                      and owner141.get("run_id") == "S23-RUN-OTHER"
                      and owner141.get("fencing") == 999
                      and not os.path.exists(config_path141 + ".tmp"),
                      "检查后接管：替换被拒绝、新持有者配置完好、临时文件已丢弃")
        finally:
            shutil.rmtree(setup141["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T141", False, "失败：%r" % exc)

    # T142（A10 P0-2）：配置恢复全程持有互斥锁——检查通过后、写临时文件前，
    # 竞争方以协作方式尝试 _mutex_acquire(timeout=0.5)，必须超时拒绝（不
    # 得进入临界区）；本进程写操作正常完成 1 次、配置为 ORIGINAL、运行成功。
    # 证明互斥锁确实覆盖“检查→写入→替换”全程，而不只是事后核对。
    try:
        setup142 = _a6_disk_setup()
        try:
            store142 = DiskClaimStore(setup142["project_dir"])
            config_path142 = os.path.join(setup142["project_dir"],
                                          "auth_config.json")
            with open(config_path142, "w", encoding="utf-8") as f:
                f.write("ORIGINAL")
            run142 = _a8_make_run(setup142, claim_store=store142,
                                  config_path=config_path142)
            race142 = {"refused": False}

            def hook142():
                try:
                    tok142 = store142._mutex_acquire(timeout=0.5)
                except StageRefused:
                    race142["refused"] = True
                    return
                store142._mutex_release(tok142)
                race142["refused"] = False
            run142._restore_config_after_check_hook = hook142
            res142 = run142.run_stage_e(
                *_a8_e_args(setup142),
                e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
            with open(config_path142, encoding="utf-8") as f:
                config142 = f.read()
            check("T142", res142 == "e-executed"
                  and race142["refused"]
                  and run142.config_restore_writes == 1
                  and config142 == "ORIGINAL"
                  and run142.config_restored
                  and not os.path.exists(store142.lock_path),
                  "互斥锁覆盖写全程：竞争方 0.5 秒超时拒绝、本进程写 1 次成功")
        finally:
            shutil.rmtree(setup142["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T142", False, "失败：%r" % exc)

    # ---- A11 新增测试 T143–T146（GT 第九轮 P1-1/P1-2/P1-3 与资源获取边界）----

    # T143（A11 P1-1）：初始化失败覆盖 RuntimeError——start_renewal()
    # 内部 Thread.start() 抛 RuntimeError 时，run_stage_e() 必须与
    # StageRefused 注入同一处理：记 acquired-init-failed、受限收尾
    # （停实例与只读对账可执行、恢复配置跳过、写操作 0 次）、锁已释放、
    # 原始 RuntimeError 原样保留（类型与消息均不变）。
    try:
        setup143 = _a6_disk_setup()
        try:
            store143 = DiskClaimStore(setup143["project_dir"])
            store143.fail_start_renewal_runtime = True
            config_path143 = os.path.join(setup143["project_dir"],
                                          "auth_config.json")
            with open(config_path143, "w", encoding="utf-8") as f:
                f.write("ORIGINAL")
            run143 = _a8_make_run(setup143, claim_store=store143,
                                  config_path=config_path143)
            try:
                run143.run_stage_e(*_a8_e_args(setup143),
                                   e_ops=[_a8_ok_op(n)
                                          for n in E_OPERATIONS])
                check("T143", False, "续租启动 RuntimeError 未拒绝")
            except RuntimeError as exc:
                with open(config_path143, encoding="utf-8") as f:
                    config143 = f.read()
                check("T143", "can't start new thread" in str(exc)
                      and run143.teardown_state == "acquired-init-failed"
                      and run143.config_restore_writes == 0
                      and run143.config_restore_skipped
                      and not run143.config_restored
                      and run143.teardown_log == ["停实例", "正式库对账"]
                      and not os.path.exists(store143.lock_path)
                      and not run143.lock_left_unreleased
                      and config143 == "ORIGINAL",
                      "初始化 RuntimeError：受限收尾、0 写操作、锁已释放、原异常保留")
            except Exception as exc:  # noqa: BLE001
                check("T143", False,
                      "原始异常被改写：%r（应为 RuntimeError）" % (exc,))
        finally:
            shutil.rmtree(setup143["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T143", False, "失败：%r" % exc)

    # T144（A11 P1-3）：配置恢复临界区的独立子进程竞争——T142 的竞争方
    # 在同一进程内，不能单独作为跨进程临界区验收证据。本测试用真实独立
    # 子进程：在父进程持有互斥锁的临界区内（钩子阻塞等待子进程完成一次
    # 获取尝试），子进程 _mutex_acquire(timeout=0.5) 必须超时拒绝；父进程
    # 写操作正常完成 1 次、配置为 ORIGINAL、运行成功。确定性同步（事件 +
    # 队列），不用 sleep/随机竞争。
    try:
        setup144 = _a6_disk_setup()
        ctx144 = multiprocessing.get_context("fork")
        q144 = ctx144.Queue()
        go144 = ctx144.Event()
        try:
            store144 = DiskClaimStore(setup144["project_dir"])
            config_path144 = os.path.join(setup144["project_dir"],
                                          "auth_config.json")
            with open(config_path144, "w", encoding="utf-8") as f:
                f.write("ORIGINAL")
            run144 = _a8_make_run(setup144, claim_store=store144,
                                  config_path=config_path144)
            race144 = {"result": None}
            worker144 = ctx144.Process(
                target=_a11_mutex_contender_worker,
                args=(setup144["project_dir"], go144, q144))
            worker144.start()
            try:
                def hook144():
                    go144.set()
                    try:
                        race144["result"] = q144.get(timeout=10)
                    except Exception:  # noqa: BLE001
                        race144["result"] = ("timeout", None)
                run144._restore_config_after_check_hook = hook144
                res144 = run144.run_stage_e(
                    *_a8_e_args(setup144),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
            finally:
                _a9_join(worker144, timeout=10)
            with open(config_path144, encoding="utf-8") as f:
                config144 = f.read()
            check("T144", res144 == "e-executed"
                  and race144["result"] is not None
                  and race144["result"][0] == "refused"
                  and run144.config_restore_writes == 1
                  and config144 == "ORIGINAL"
                  and run144.config_restored
                  and not os.path.exists(store144.lock_path),
                  "独立子进程竞争方 0.5 秒超时拒绝、本进程写 1 次成功")
        finally:
            shutil.rmtree(setup144["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T144", False, "失败：%r" % exc)

    # T145（A11 P1-2）：互斥锁释放失败必须检查——_restore_config() 的
    # finally 里 _mutex_release() 返回 False 时（注入），写操作本身已
    # 成功，但运行不得报告成功：config_mutex_release_failed 为真、拒绝
    # 消息含“互斥锁释放失败”与“人工恢复”、互斥锁文件仍在（未被释放）。
    try:
        setup145 = _a6_disk_setup()
        try:
            store145 = DiskClaimStore(setup145["project_dir"])
            config_path145 = os.path.join(setup145["project_dir"],
                                          "auth_config.json")
            with open(config_path145, "w", encoding="utf-8") as f:
                f.write("ORIGINAL")
            run145 = _a8_make_run(setup145, claim_store=store145,
                                  config_path=config_path145)
            run145.fail_restore_mutex_release = True
            try:
                run145.run_stage_e(
                    *_a8_e_args(setup145),
                    e_ops=[_a8_ok_op(n) for n in E_OPERATIONS])
                check("T145", False, "互斥锁释放失败仍报告成功")
            except StageRefused as exc:
                with open(config_path145, encoding="utf-8") as f:
                    config145 = f.read()
                check("T145", "互斥锁释放失败" in str(exc)
                      and "人工恢复" in str(exc)
                      and run145.config_mutex_release_failed
                      and run145.config_restore_writes == 1
                      and config145 == "ORIGINAL"
                      and os.path.exists(store145.mutex_path)
                      and not os.path.exists(store145.lock_path),
                      "互斥锁释放失败：已记录、拒绝并报人工恢复、互斥锁仍在")
        finally:
            shutil.rmtree(setup145["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T145", False, "失败：%r" % exc)

    # T146（A11 资源获取边界）：acquire_lock() 在 O_EXCL 创建锁文件之后，
    # os.write()/os.fsync() 可能抛 OSError。失败只允许身份核实后清理本进程
    # 创建的残留锁；无法确认身份时保留现场并报告人工恢复；绝不误删他人锁。
    # 四子情形：(a) 写前失败（空残留）→ 已清理；(b) 部分写入（截断内容）
    # → 保留；(c) 写全后 fsync 失败（内容完整、归属本进程）→ 已清理；
    # (d) 清理前他进程替换残留锁（inode 已变）→ 不删、保留。
    try:
        ok146 = True
        detail146 = []
        for label146, mode146 in (("写前失败", "write-empty"),
                                 ("部分写入", "write-partial"),
                                 ("fsync 失败", "fsync")):
            setup146 = _a6_disk_setup()
            try:
                store146 = DiskClaimStore(setup146["project_dir"])
                store146.fail_lock_write_mode = mode146
                try:
                    store146.acquire_lock(E_RUN_ID)
                    ok146 = False
                    detail146.append("%s：写入失败未拒绝" % label146)
                except StageRefused as exc:
                    if mode146 == "write-partial":
                        sub_ok146 = ("人工恢复" in str(exc)
                                     and os.path.exists(store146.lock_path))
                    else:
                        sub_ok146 = ("已清理" in str(exc)
                                     and not os.path.exists(store146.lock_path))
                    if not sub_ok146:
                        ok146 = False
                        detail146.append(
                            "%s：残留处理断言失败（锁在=%s，消息=%r）"
                            % (label146,
                               os.path.exists(store146.lock_path), str(exc)))
            finally:
                shutil.rmtree(setup146["base"], ignore_errors=True)
        # (d) 清理前他进程替换残留锁：unlink 后重建，inode 已变。
        setup146d = _a6_disk_setup()
        try:
            store146d = DiskClaimStore(setup146d["project_dir"])
            store146d.fail_lock_write_mode = "write-empty"

            def hook146d_replace():
                try:
                    os.unlink(store146d.lock_path)
                except OSError:
                    pass
                with open(store146d.lock_path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(
                        {"owner_pid": 999999, "run_id": "S23-RUN-OTHER",
                         "fencing": 999,
                         "acquired_at": _iso(datetime.now(CST)),
                         "lease_expires": _iso(datetime.now(CST)
                                               + timedelta(seconds=120))},
                        sort_keys=True))
            store146d._acquire_residual_hook = hook146d_replace
            try:
                store146d.acquire_lock(E_RUN_ID)
                ok146 = False
                detail146.append("他人替换：写入失败未拒绝")
            except StageRefused as exc:
                owner146d = _a9_lock_owner(store146d)
                sub_ok146 = ("人工恢复" in str(exc)
                             and os.path.exists(store146d.lock_path)
                             and owner146d.get("run_id") == "S23-RUN-OTHER"
                             and owner146d.get("owner_pid") == 999999)
                if not sub_ok146:
                    ok146 = False
                    detail146.append(
                        "他人替换：他人锁被动过或消息不对（锁在=%s，归属=%r）"
                        % (os.path.exists(store146d.lock_path),
                           owner146d))
        finally:
            shutil.rmtree(setup146d["base"], ignore_errors=True)
        check("T146", ok146,
              "锁文件创建残留清理：" + "; ".join(detail146)
              if detail146 else
              "锁文件创建残留清理：四子情形均按身份核实规则处理")
    except Exception as exc:  # noqa: BLE001
        check("T146", False, "失败：%r" % exc)


    # ---- A12 新增测试 T147–T153（GT 第十轮 P1-1/P1-2）----

    # T147–T150（A12 P1-1）：_mutex_acquire() 在 O_EXCL 创建互斥锁文件之后，
    # os.write()/os.fsync() 可能抛 OSError。失败只允许身份核实后清理本进程
    # 创建的残留互斥锁；无法确认身份时保留现场并报告人工恢复；绝不误删他人锁；
    # 不重试。四子情形：T147 写前失败（空残留）→ 已清理；T148 部分写入
    # （截断内容）→ 保留；T149 写全后 fsync 失败（内容完整、归属本进程）
    # → 已清理；T150 清理前他进程替换残留互斥锁（inode 已变）→ 不删、保留。

    # T147（A12 P1-1）：互斥锁写前失败——空残留已清理、拒绝并报告。
    try:
        setup147 = _a6_disk_setup()
        try:
            store147 = DiskClaimStore(setup147["project_dir"])
            store147.fail_mutex_write_mode = "write-empty"
            try:
                store147._mutex_acquire(timeout=5.0)
                check("T147", False, "互斥锁写入失败未拒绝")
            except StageRefused as exc:
                check("T147", "已清理" in str(exc)
                      and not os.path.exists(store147.mutex_path),
                      "互斥锁写前失败：空残留已清理、拒绝并报告")
        finally:
            shutil.rmtree(setup147["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T147", False, "失败：%r" % exc)

    # T148（A12 P1-1）：互斥锁部分写入——截断内容无法解析，身份无法确认，
    # 残留保留现场、拒绝并报人工恢复。
    try:
        setup148 = _a6_disk_setup()
        try:
            store148 = DiskClaimStore(setup148["project_dir"])
            store148.fail_mutex_write_mode = "write-partial"
            try:
                store148._mutex_acquire(timeout=5.0)
                check("T148", False, "互斥锁写入失败未拒绝")
            except StageRefused as exc:
                try:
                    with open(store148.mutex_path, "rb") as f:
                        raw148 = f.read()
                    json.loads(raw148.decode("utf-8"))
                    parseable148 = True
                except Exception:  # noqa: BLE001
                    parseable148 = False
                check("T148", "人工恢复" in str(exc)
                      and os.path.exists(store148.mutex_path)
                      and not parseable148,
                      "互斥锁部分写入：截断内容无法解析、保留现场、报人工恢复")
        finally:
            shutil.rmtree(setup148["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T148", False, "失败：%r" % exc)

    # T149（A12 P1-1）：互斥锁写全后 fsync 失败——内容完整且归属本进程
    # 本次创建，残留已清理、拒绝并报告。
    try:
        setup149 = _a6_disk_setup()
        try:
            store149 = DiskClaimStore(setup149["project_dir"])
            store149.fail_mutex_write_mode = "fsync"
            try:
                store149._mutex_acquire(timeout=5.0)
                check("T149", False, "互斥锁写入失败未拒绝")
            except StageRefused as exc:
                check("T149", "已清理" in str(exc)
                      and not os.path.exists(store149.mutex_path),
                      "互斥锁 fsync 失败：内容完整归属本进程、残留已清理")
        finally:
            shutil.rmtree(setup149["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T149", False, "失败：%r" % exc)

    # T150（A12 P1-1）：清理前他进程替换残留互斥锁——钩子在清理核对前
    # unlink 并重建他人互斥锁（inode 已变），清理不得删、他人锁完好。
    try:
        setup150 = _a6_disk_setup()
        try:
            store150 = DiskClaimStore(setup150["project_dir"])
            store150.fail_mutex_write_mode = "write-empty"

            def hook150_replace():
                try:
                    os.unlink(store150.mutex_path)
                except OSError:
                    pass
                with open(store150.mutex_path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(
                        {"owner_pid": 999999, "nonce": "OTHER-NONCE",
                         "at": _iso(datetime.now(CST))}, sort_keys=True))
            store150._mutex_cleanup_hook = hook150_replace
            try:
                store150._mutex_acquire(timeout=5.0)
                check("T150", False, "互斥锁写入失败未拒绝")
            except StageRefused as exc:
                try:
                    with open(store150.mutex_path, "rb") as f:
                        holder150 = json.loads(f.read().decode("utf-8"))
                except Exception:  # noqa: BLE001
                    holder150 = {}
                check("T150", "人工恢复" in str(exc)
                      and os.path.exists(store150.mutex_path)
                      and holder150.get("owner_pid") == 999999
                      and holder150.get("nonce") == "OTHER-NONCE",
                      "清理前他人替换互斥锁：他人锁完好、保留现场、报人工恢复")
        finally:
            shutil.rmtree(setup150["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T150", False, "失败：%r" % exc)

    # T151（A12 P1-2）：续租调用点的释放失败——(a) 直接调 renew_lease()：
    # 续租数据已写入（renew_nonce 落盘、fencing 在消息中写明），但互斥锁
    # 实际未释放，不得返回 fencing 报告续租正常成功；(b) 续租线程路径：
    # LeaseRenewer 调 renew_lease() 遇释放失败时，线程须记下 StageRefused
    # 并停表，主流程经 stop_renewal() 感知（error 非空、线程已退出），
    # 不得只记一个局部标志就完事；两次续租均不计 renew_count。
    try:
        ok151 = True
        detail151 = []
        setup151 = _a6_disk_setup()
        try:
            store151 = DiskClaimStore(setup151["project_dir"])
            store151.acquire_lock(E_RUN_ID)
            fencing151 = _a9_lock_owner(store151).get("fencing")
            store151.fail_mutex_release_contexts = {"renew"}
            try:
                store151.renew_lease(E_RUN_ID)
                ok151 = False
                detail151.append("直接续租：释放失败仍报告成功")
            except StageRefused as exc:
                owner151 = _a9_lock_owner(store151)
                sub_ok151 = ("续租成功但互斥锁释放失败" in str(exc)
                             and "人工恢复" in str(exc)
                             and ("fencing=%r" % fencing151) in str(exc)
                             and owner151.get("renew_nonce") is not None
                             and os.path.exists(store151.mutex_path)
                             and store151.renew_mutex_release_failed
                             and [f["context"] for f in
                                  store151.mutex_release_failures] == ["renew"])
                if not sub_ok151:
                    ok151 = False
                    detail151.append(
                        "直接续租：断言失败（消息=%r，互斥锁在=%s）"
                        % (str(exc), os.path.exists(store151.mutex_path)))
        finally:
            shutil.rmtree(setup151["base"], ignore_errors=True)
        setup151b = _a6_disk_setup()
        try:
            store151b = DiskClaimStore(setup151b["project_dir"])
            store151b.acquire_lock(E_RUN_ID)
            store151b.fail_mutex_release_contexts = {"renew"}
            renewer151b = store151b.start_renewal(E_RUN_ID, interval=0.05)
            renewer151b.join(timeout=10)
            alive151b, err151b = store151b.stop_renewal(renewer151b)
            sub_ok151b = (not alive151b
                          and isinstance(err151b, StageRefused)
                          and "互斥锁释放失败" in str(err151b)
                          and store151b.renew_count == 0
                          and os.path.exists(store151b.mutex_path)
                          and [f["context"] for f in
                               store151b.mutex_release_failures] == ["renew"])
            if not sub_ok151b:
                ok151 = False
                detail151.append(
                    "续租线程：未停表或未上报（alive=%s，error=%r）"
                    % (alive151b, err151b))
        finally:
            shutil.rmtree(setup151b["base"], ignore_errors=True)
        check("T151", ok151,
              "续租释放失败：" + "; ".join(detail151)
              if detail151 else
              "续租释放失败：数据已写入但不得报成功、线程停表并上报、台账已记")
    except Exception as exc:  # noqa: BLE001
        check("T151", False, "失败：%r" % exc)

    # T152（A12 P1-2）：接管调用点的释放失败——对 expired-dead 锁接管：
    # 接管本身成功（锁已是本运行、fencing 旧值 + 1），但互斥锁未释放，
    # acquire_lock() 不得返回 True 报告正常成功；拒绝消息须分开表达
    # “接管成功”与“互斥锁释放失败”，并报人工恢复；互斥锁文件仍在。
    try:
        setup152 = _a6_disk_setup()
        try:
            store152 = DiskClaimStore(setup152["project_dir"])
            stale152 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                        "fencing": 3,
                        "acquired_at": _iso(E_APPROVED_AT),
                        "lease_expires": _iso(datetime.now(CST)
                                              - timedelta(seconds=60))}
            with open(store152.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale152, sort_keys=True))
            store152.fail_mutex_release_contexts = {"takeover"}
            try:
                store152.acquire_lock(E_RUN_ID)
                check("T152", False, "接管互斥锁释放失败仍报告成功")
            except StageRefused as exc:
                owner152 = _a9_lock_owner(store152)
                check("T152", "接管互斥锁释放失败" in str(exc)
                      and "接管成功" in str(exc)
                      and "人工恢复" in str(exc)
                      and owner152.get("run_id") == E_RUN_ID
                      and owner152.get("fencing") == 4
                      and os.path.exists(store152.mutex_path)
                      and store152.takeover_mutex_release_failed
                      and [f["context"] for f in
                           store152.mutex_release_failures] == ["takeover"],
                      "接管释放失败：接管结果与释放失败分开表达、锁已接管、互斥锁仍在")
        finally:
            shutil.rmtree(setup152["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T152", False, "失败：%r" % exc)

    # T153（A13 修订，GT 第十一轮明令修改原有断言——旧断言把“互斥保护
    # 释放失败后仍然删除过期锁”当成正确结果，是测试本身的错误预期，
    # 不是历史测试篡改；旧断言/新断言/改动理由见报告第一节（三）与 Diff）：
    # (a) 直接调 _cleanup_stale_intent()：返回值与台账不变（该函数本身
    # 未改，仍返回 {"acquired": True, "mutex_release_failed": True}，
    # 互斥锁文件仍在、台账已记）；
    # (b) recover() 释放失败路径：对 expired-dead 锁恢复时，释放失败须
    # 记入动作清单（"intent-cleanup-mutex-release-failed"）并追加拒绝
    # 标记（"recover-refused-mutex-release-failed"），claim.lock 必须
    # 保留（内容逐字节不变）、"broke-expired-lock" 不得出现；
    # (c) recover() 获取失败路径：互斥锁被存活持有者占用、
    # _cleanup_stale_intent() 返回 acquired=False 时，recover() 须记
    # "recover-refused-mutex-not-acquired" 并立即停止，claim.lock 与
    # 互斥锁文件必须保留、"broke-expired-lock" 不得出现。
    try:
        ok153 = True
        detail153 = []
        setup153 = _a6_disk_setup()
        try:
            store153 = DiskClaimStore(setup153["project_dir"])
            store153.fail_mutex_release_contexts = {"intent-cleanup"}
            res153 = store153._cleanup_stale_intent()
            sub_ok153 = (res153 == {"acquired": True,
                                    "mutex_release_failed": True}
                         and store153.last_intent_cleanup_release_failed
                         and os.path.exists(store153.mutex_path)
                         and [f["context"] for f in
                              store153.mutex_release_failures]
                         == ["intent-cleanup"])
            if not sub_ok153:
                ok153 = False
                detail153.append("直接清理：返回值或台账不对（%r）" % (res153,))
        finally:
            shutil.rmtree(setup153["base"], ignore_errors=True)
        setup153b = _a6_disk_setup()
        try:
            store153b = DiskClaimStore(setup153b["project_dir"])
            stale153b = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                         "fencing": 1,
                         "acquired_at": _iso(E_APPROVED_AT),
                         "lease_expires": _iso(datetime.now(CST)
                                               - timedelta(seconds=60))}
            with open(store153b.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale153b, sort_keys=True))
            with open(store153b.lock_path, "rb") as f:
                before153b = f.read()
            store153b.fail_mutex_release_contexts = {"intent-cleanup"}
            actions153b = store153b.recover()
            with open(store153b.lock_path, "rb") as f:
                after153b = f.read()
            sub_ok153b = ("intent-cleanup-mutex-release-failed" in actions153b
                          and "recover-refused-mutex-release-failed" in actions153b
                          and "broke-expired-lock" not in actions153b
                          and before153b == after153b
                          and os.path.exists(store153b.lock_path)
                          and store153b.last_intent_cleanup_release_failed)
            if not sub_ok153b:
                ok153 = False
                detail153.append(
                    "recover 释放失败路径：动作清单或锁文件不对（%r）"
                    % (actions153b,))
        finally:
            shutil.rmtree(setup153b["base"], ignore_errors=True)
        setup153c = _a6_disk_setup()
        try:
            store153c = DiskClaimStore(setup153c["project_dir"])
            stale153c = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                         "fencing": 1,
                         "acquired_at": _iso(E_APPROVED_AT),
                         "lease_expires": _iso(datetime.now(CST)
                                               - timedelta(seconds=60))}
            with open(store153c.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale153c, sort_keys=True))
            with open(store153c.lock_path, "rb") as f:
                before153c = f.read()
            # 伪造一份存活持有者的互斥锁（owner_pid 为本进程、at 为当前，
            # 不陈旧、不死亡）：_cleanup_stale_intent() 获取互斥锁须超时
            # 拒绝，返回 acquired=False；不靠另一进程，确定性制造获取失败。
            live_mutex153c = {"owner_pid": os.getpid(),
                              "nonce": "FAKE-LIVE-MUTEX-153C",
                              "at": _iso(datetime.now(CST))}
            with open(store153c.mutex_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(live_mutex153c, sort_keys=True))
            with open(store153c.mutex_path, "rb") as f:
                mutex_before153c = f.read()
            actions153c = store153c.recover()
            with open(store153c.lock_path, "rb") as f:
                after153c = f.read()
            with open(store153c.mutex_path, "rb") as f:
                mutex_after153c = f.read()
            sub_ok153c = ("recover-refused-mutex-not-acquired" in actions153c
                          and "broke-expired-lock" not in actions153c
                          and before153c == after153c
                          and mutex_before153c == mutex_after153c
                          and os.path.exists(store153c.lock_path)
                          and os.path.exists(store153c.mutex_path))
            if not sub_ok153c:
                ok153 = False
                detail153.append(
                    "recover 获取失败路径：动作清单或锁文件不对（%r）"
                    % (actions153c,))
        finally:
            shutil.rmtree(setup153c["base"], ignore_errors=True)
        check("T153", ok153,
              "意向清理释放/获取失败：" + "; ".join(detail153)
              if detail153 else
              "意向清理释放/获取失败：直接清理返回值明确；recover 两路均"
              "拒绝删除 claim.lock、原锁与互斥锁文件逐字节保留")
    except Exception as exc:  # noqa: BLE001
        check("T153", False, "失败：%r" % exc)

    # ---- A13 新增测试 T154–T155（GT 第十一轮 P1-1/P1-2）----

    # T154（A13 P1-1）：互斥锁静默短写——(a) fail_mutex_write_mode =
    # "write-short"：只写前 10 字节且不抛异常，长度检查须捕获并按写入
    # 失败处理：拒绝消息含“短写”与“人工恢复”，互斥锁文件仍在且内容为
    # 截断 JSON（无法解析，身份确实无法确认），绝不返回 token；
    # (b) 对照：无注入时正常写全，返回 token，锁文件内容可解析且
    # owner_pid/nonce 与 token 一致，释放后无残留——证明长度检查不误伤
    # 正常完整写入。
    try:
        ok154 = True
        detail154 = []
        setup154 = _a6_disk_setup()
        try:
            store154 = DiskClaimStore(setup154["project_dir"])
            store154.fail_mutex_write_mode = "write-short"
            try:
                store154._mutex_acquire(timeout=5.0)
                ok154 = False
                detail154.append("静默短写未拒绝、返回了 token")
            except StageRefused as exc:
                try:
                    with open(store154.mutex_path, "rb") as f:
                        raw154 = f.read()
                    json.loads(raw154.decode("utf-8"))
                    parseable154 = True
                except Exception:  # noqa: BLE001
                    parseable154 = False
                sub_ok154 = ("短写" in str(exc)
                             and "人工恢复" in str(exc)
                             and os.path.exists(store154.mutex_path)
                             and not parseable154
                             and len(raw154) == 10)
                if not sub_ok154:
                    ok154 = False
                    detail154.append(
                        "静默短写：拒绝消息或残留不对（消息=%r，残留字节=%s）"
                        % (str(exc), len(raw154) if 'raw154' in dir() else "?"))
        finally:
            shutil.rmtree(setup154["base"], ignore_errors=True)
        setup154b = _a6_disk_setup()
        try:
            store154b = DiskClaimStore(setup154b["project_dir"])
            token154b = store154b._mutex_acquire(timeout=5.0)
            with open(store154b.mutex_path, "rb") as f:
                holder154b = json.loads(f.read().decode("utf-8"))
            released154b = store154b._mutex_release(token154b)
            sub_ok154b = (token154b is not None
                          and holder154b.get("nonce") == token154b
                          and holder154b.get("owner_pid") == os.getpid()
                          and released154b
                          and not os.path.exists(store154b.mutex_path))
            if not sub_ok154b:
                ok154 = False
                detail154.append("正常写全对照：token/身份/释放不对")
        finally:
            shutil.rmtree(setup154b["base"], ignore_errors=True)
        check("T154", ok154,
              "互斥锁静默短写：" + "; ".join(detail154)
              if detail154 else
              "互斥锁静默短写：短写被长度检查捕获、保留现场报人工恢复；"
              "正常写全不受影响")
    except Exception as exc:  # noqa: BLE001
        check("T154", False, "失败：%r" % exc)

    # T155（A13 P1-2）：独立进程持有互斥锁期间启动 recover()——真实子进程
    #（fork，复用 _a9_mutex_holder_worker）持互斥锁后，父进程对 expired-dead
    # 的 claim.lock 调 recover()：recover() 须拒绝删除 claim.lock（动作清单
    # 含 "recover-refused-mutex-not-acquired"、不含 "broke-expired-lock"），
    # 原始 claim.lock 内容逐字节不变，竞争进程的互斥锁文件仍在且身份不变
    #（owner_pid 为持有者进程、nonce 为持有者 token）；持有者放行后须能正常
    # 释放互斥锁，无残留。不得用线程代替进程。
    try:
        setup155 = _a6_disk_setup()
        ctx155 = multiprocessing.get_context("fork")
        q155 = ctx155.Queue()
        die155 = ctx155.Event()
        proc155 = ctx155.Process(
            target=_a9_mutex_holder_worker,
            args=(setup155["project_dir"], q155, die155))
        proc155.start()
        try:
            store155 = DiskClaimStore(setup155["project_dir"])
            msg155 = q155.get(timeout=15)
            held155 = (msg155[0] == "acquired")
            holder_pid155 = msg155[1]
            holder_token155 = msg155[2]
            stale155 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                        "fencing": 1,
                        "acquired_at": _iso(E_APPROVED_AT),
                        "lease_expires": _iso(datetime.now(CST)
                                              - timedelta(seconds=60))}
            with open(store155.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale155, sort_keys=True))
            with open(store155.lock_path, "rb") as f:
                before155 = f.read()
            with open(store155.mutex_path, "rb") as f:
                mutex_before155 = f.read()
            actions155 = store155.recover()
            with open(store155.lock_path, "rb") as f:
                after155 = f.read()
            with open(store155.mutex_path, "rb") as f:
                mutex_after155 = f.read()
                holder155 = json.loads(mutex_after155.decode("utf-8"))
            gate_ok155 = (held155
                          and "recover-refused-mutex-not-acquired" in actions155
                          and "broke-expired-lock" not in actions155
                          and before155 == after155
                          and mutex_before155 == mutex_after155
                          and holder155.get("owner_pid") == holder_pid155
                          and holder155.get("nonce") == holder_token155
                          and os.path.exists(store155.lock_path)
                          and os.path.exists(store155.mutex_path))
            die155.set()
            proc155.join(timeout=15)
            released_msg155 = q155.get(timeout=15)
            released_ok155 = (released_msg155[0] == "released"
                              and released_msg155[2] is True)
            check("T155", gate_ok155 and released_ok155,
                  "独立进程持互斥锁期间 recover()：拒绝删除 claim.lock、"
                  "竞争进程锁状态与原始锁文件完整、持有者可正常释放")
        finally:
            _a9_join(proc155)
            shutil.rmtree(setup155["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T155", False, "失败：%r" % exc)

    # ---- A14 新增测试 T156–T161（GT 第十二轮 P1/P1/P2）----
    # T156（A14 P1 .tmp 并发安全）：有效活动锁持有期间存在正在写入的认领
    # .tmp（真实子进程取锁后写 .tmp 并保持 fd 打开），父进程调 recover()：
    # recover() 不得删除该 .tmp（动作清单含 "tmp-cleanup-skipped-live-lock"、
    # 不含任何 removed-tmp），.tmp 内容逐字节不变、文件仍在。
    try:
        setup156 = _a6_disk_setup()
        ctx156 = multiprocessing.get_context("fork")
        q156 = ctx156.Queue()
        die156 = ctx156.Event()
        proc156 = ctx156.Process(
            target=_a14_claim_tmp_holder_worker,
            args=(setup156["project_dir"], q156, die156,
                  E_APPROVAL_ID, 120, 0))
        proc156.start()
        try:
            store156 = DiskClaimStore(setup156["project_dir"])
            msg156 = q156.get(timeout=15)
            held156 = (msg156[0] == "holding")
            tmp_path156 = os.path.join(store156.claims_dir,
                                       E_APPROVAL_ID + ".tmp")
            with open(tmp_path156, "rb") as f:
                before156 = f.read()
            actions156 = store156.recover()
            with open(tmp_path156, "rb") as f:
                after156 = f.read()
            ok156 = (held156
                     and msg156[2] == before156
                     and before156 == after156
                     and "tmp-cleanup-skipped-live-lock" in actions156
                     and not any(a156.startswith("removed-tmp:")
                                 for a156 in actions156)
                     and os.path.exists(tmp_path156))
            die156.set()
            proc156.join(timeout=15)
            check("T156", ok156,
                  "有效活动锁持有期间正在写入的认领 .tmp：recover() 不得删除、"
                  "内容逐字节不变")
        finally:
            _a9_join(proc156)
            shutil.rmtree(setup156["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T156", False, "失败：%r" % exc)

    # T157（A14 P1 .tmp 并发安全）：expired-live 锁情况下，同样不得删除
    # 活动临时文件——真实子进程取锁（租约 2 秒），3 秒后再写 .tmp（此时锁
    # 已过期但持有进程仍存活），父进程调 recover()：动作清单含
    # "live-expired-lock-kept" 与 "tmp-cleanup-skipped-live-lock"、不含
    # 任何 removed-tmp；.tmp 内容逐字节不变、文件仍在。
    try:
        setup157 = _a6_disk_setup()
        ctx157 = multiprocessing.get_context("fork")
        q157 = ctx157.Queue()
        die157 = ctx157.Event()
        proc157 = ctx157.Process(
            target=_a14_claim_tmp_holder_worker,
            args=(setup157["project_dir"], q157, die157,
                  E_APPROVAL_ID, 2, 3))
        proc157.start()
        try:
            store157 = DiskClaimStore(setup157["project_dir"])
            msg157 = q157.get(timeout=15)
            held157 = (msg157[0] == "holding")
            tmp_path157 = os.path.join(store157.claims_dir,
                                       E_APPROVAL_ID + ".tmp")
            with open(tmp_path157, "rb") as f:
                before157 = f.read()
            actions157 = store157.recover()
            with open(tmp_path157, "rb") as f:
                after157 = f.read()
            ok157 = (held157
                     and msg157[2] == before157
                     and before157 == after157
                     and "live-expired-lock-kept" in actions157
                     and "tmp-cleanup-skipped-live-lock" in actions157
                     and not any(a157.startswith("removed-tmp:")
                                 for a157 in actions157)
                     and os.path.exists(tmp_path157))
            die157.set()
            proc157.join(timeout=15)
            check("T157", ok157,
                  "expired-live 锁下正在写入的认领 .tmp：recover() 不得删除、"
                  "内容逐字节不变")
        finally:
            _a9_join(proc157)
            shutil.rmtree(setup157["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T157", False, "失败：%r" % exc)

    # T158（A14 P1 认领锁短写）：(a) fail_claim_lock_write_mode =
    # "write-short" 注入：只写前 10 字节且不抛异常，acquire_lock() 须以
    # 长度检查捕获、按写入失败处理——拒绝消息含“短写”与“人工恢复”，
    # 锁文件仍在、残留恰 10 字节且无法解析，无 True 返回；(b) 无注入
    # 正常写全对照：返回 True，锁文件内容可解析且 owner_pid/run_id
    # 与本进程一致，释放后无残留。
    try:
        setup158a = _a6_disk_setup()
        setup158b = _a6_disk_setup()
        try:
            store158a = DiskClaimStore(setup158a["project_dir"])
            store158a.fail_claim_lock_write_mode = "write-short"
            refused158 = None
            try:
                store158a.acquire_lock(E_RUN_ID)
            except StageRefused as exc:
                refused158 = str(exc)
            short_ok158 = (refused158 is not None
                           and "短写" in refused158
                           and "人工恢复" in refused158
                           and os.path.exists(store158a.lock_path))
            if short_ok158:
                with open(store158a.lock_path, "rb") as f:
                    raw158 = f.read()
                try:
                    json.loads(raw158.decode("utf-8"))
                    parsed158 = True
                except Exception:  # noqa: BLE001
                    parsed158 = False
                short_ok158 = (len(raw158) == 10 and not parsed158)
            store158b = DiskClaimStore(setup158b["project_dir"])
            full_ok158 = False
            if store158b.acquire_lock(E_RUN_ID):
                with open(store158b.lock_path, "rb") as f:
                    owner158 = json.loads(f.read().decode("utf-8"))
                released158 = store158b.release_lock(E_RUN_ID)
                full_ok158 = (owner158.get("owner_pid") == os.getpid()
                              and owner158.get("run_id") == E_RUN_ID
                              and released158
                              and not os.path.exists(store158b.lock_path))
            check("T158", short_ok158 and full_ok158,
                  "认领锁静默短写：拒绝消息含“短写”与“人工恢复”、残留恰 "
                  "10 字节且无法解析；无注入时写全、身份一致、释放无残留")
        finally:
            shutil.rmtree(setup158a["base"], ignore_errors=True)
            shutil.rmtree(setup158b["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T158", False, "失败：%r" % exc)

    # T159（A14 P2 接管意向短写）：expired-dead 锁 + fail_intent_write_mode
    # = "write-short" 注入：意向只写前 10 字节且不抛异常，_takeover_lock()
    # 须以长度检查捕获、按失败处理——acquire_lock() 经 3 次重试后仍以
    # StageRefused 拒绝（不接管、不换锁），原始 claim.lock 内容逐字节不变、
    # 文件仍在，意向文件无残留；无注入对照：同一 setup 接管成功（锁换成
    # 本进程、fencing +1）。
    try:
        setup159 = _a6_disk_setup()
        try:
            store159 = DiskClaimStore(setup159["project_dir"])
            stale159 = {"owner_pid": 999999, "run_id": "S23-RUN-DEAD",
                        "fencing": 3,
                        "acquired_at": _iso(E_APPROVED_AT),
                        "lease_expires": _iso(datetime.now(CST)
                                              - timedelta(seconds=60))}
            with open(store159.lock_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(stale159, sort_keys=True))
            with open(store159.lock_path, "rb") as f:
                before159 = f.read()
            store159.fail_intent_write_mode = "write-short"
            refused159 = None
            try:
                store159.acquire_lock(E_RUN_ID)
            except StageRefused as exc:
                refused159 = str(exc)
            intent_path159 = store159.lock_path + ".takeover"
            short_ok159 = (refused159 is not None
                           and not os.path.exists(intent_path159))
            with open(store159.lock_path, "rb") as f:
                after159 = f.read()
            short_ok159 = short_ok159 and before159 == after159
            store159.fail_intent_write_mode = None
            took159b = store159.acquire_lock(E_RUN_ID)
            with open(store159.lock_path, "rb") as f:
                owner159 = json.loads(f.read().decode("utf-8"))
            full_ok159 = (took159b is True
                          and owner159.get("owner_pid") == os.getpid()
                          and owner159.get("run_id") == E_RUN_ID
                          and owner159.get("fencing") == 4)
            check("T159", short_ok159 and full_ok159,
                  "接管意向静默短写：不接管、不换锁、意向无残留；无注入时"
                  "接管成功、fencing +1")
        finally:
            shutil.rmtree(setup159["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T159", False, "失败：%r" % exc)

    # T160（A14 P1 .tmp 并发安全，absent 竞争）：claims/ 下有一个崩溃残留
    # .tmp、无认领锁（absent）。父进程调 recover()：清扫持互斥锁、重读
    # 状态为 absent 后进入删除循环；钩子在删除前放行真实子进程，子进程
    # 立即取认领锁并调 claim_approval() 写认领记录（须等互斥锁释放后才
    # 能写，认领完成时间晚于 recover() 返回时间）；recover() 须删掉旧残留
    # .tmp（动作清单含 "removed-tmp:S23-APPROVAL-OLD.tmp"），且不得删子
    # 进程新建的认领 .tmp（动作清单不含 "removed-tmp:<E_APPROVAL_ID>.tmp"，
    # 认领记录文件完整、approval_id 一致）。
    try:
        setup160 = _a6_disk_setup()
        ctx160 = multiprocessing.get_context("fork")
        q160 = ctx160.Queue()
        go160 = ctx160.Event()
        proc160 = ctx160.Process(
            target=_a14_claim_racer_worker,
            args=(setup160["project_dir"], go160, q160, E_APPROVAL_ID))
        proc160.start()
        try:
            store160 = DiskClaimStore(setup160["project_dir"])
            stale_tmp160 = os.path.join(store160.claims_dir,
                                        "S23-APPROVAL-OLD.tmp")
            with open(stale_tmp160, "w", encoding="utf-8") as f:
                f.write('{"approval_id": "S23-APPROVAL-OLD", "run_id": ')
            hook_calls160 = []

            def hook160():
                hook_calls160.append(time.monotonic())
                go160.set()
                msg = q160.get(timeout=15)
                assert msg[0] == "ready", msg
                time.sleep(0.3)

            store160._tmp_sweep_hook = hook160
            actions160 = store160.recover()
            t_recover_done160 = time.monotonic()
            msg160 = q160.get(timeout=15)
            claimed_ok160 = (msg160[0] == "claimed"
                            and msg160[2].get("approval_id") == E_APPROVAL_ID
                            and msg160[3] > t_recover_done160)
            claim_path160 = store160._claim_path(E_APPROVAL_ID)
            with open(claim_path160, "rb") as f:
                record160 = json.loads(f.read().decode("utf-8"))
            ok160 = (len(hook_calls160) == 1
                     and "removed-tmp:S23-APPROVAL-OLD.tmp" in actions160
                     and not any(a160 == "removed-tmp:%s.tmp" % E_APPROVAL_ID
                                 for a160 in actions160)
                     and claimed_ok160
                     and record160.get("approval_id") == E_APPROVAL_ID
                     and record160.get("run_id") == E_RUN_ID
                     and not os.path.exists(stale_tmp160)
                     and not os.path.exists(
                         os.path.join(store160.claims_dir,
                                      E_APPROVAL_ID + ".tmp")))
            proc160.join(timeout=15)
            check("T160", ok160,
                  "absent 状态并发新建认领锁与 .tmp 清理竞争：旧残留 .tmp "
                  "被删、新认领 .tmp 不被删、认领在清扫互斥释放后完成")
        finally:
            _a9_join(proc160)
            shutil.rmtree(setup160["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T160", False, "失败：%r" % exc)

    # T161（A14 P1 claim_approval 互斥锁释放失败）：正常取锁后调
    # claim_approval()，fail_mutex_release_contexts 含 "claim-approval"
    # 注入释放失败——认领记录已落盘（文件完整、approval_id 一致），
    # claim_approval() 须以 StageRefused 拒绝并报“已落盘”“人工恢复”，
    # 不得静默返回记录假装正常成功；互斥锁文件仍在（释放失败现场保留）。
    try:
        setup161 = _a6_disk_setup()
        try:
            store161 = DiskClaimStore(setup161["project_dir"])
            store161.acquire_lock(E_RUN_ID)
            store161.fail_mutex_release_contexts = {"claim-approval"}
            refused161 = None
            try:
                store161.claim_approval(E_APPROVAL_ID, E_RUN_ID,
                                        E_INSTANCE, E_NOW_IN_WINDOW)
            except StageRefused as exc:
                refused161 = str(exc)
            claim_path161 = store161._claim_path(E_APPROVAL_ID)
            record161 = None
            if os.path.exists(claim_path161):
                with open(claim_path161, "rb") as f:
                    record161 = json.loads(f.read().decode("utf-8"))
            ok161 = (refused161 is not None
                     and "已落盘" in refused161
                     and "人工恢复" in refused161
                     and record161 is not None
                     and record161.get("approval_id") == E_APPROVAL_ID
                     and record161.get("run_id") == E_RUN_ID
                     and os.path.exists(store161.tmp_mutex_path))
            check("T161", ok161,
                  "claim_approval 互斥锁释放失败：认领记录已落盘、拒绝并报"
                  "人工恢复、专用 .tmp 互斥锁现场保留")
        finally:
            shutil.rmtree(setup161["base"], ignore_errors=True)
    except Exception as exc:  # noqa: BLE001
        check("T161", False, "失败：%r" % exc)


    return results


# ---------------------------------------------------------------- A9 跨进程测试工作函数
# 真实子进程（multiprocessing，fork 启动方式，Linux 环境），不得用
# threading.Barrier 冒充进程竞争；进程间同步用 multiprocessing.Barrier /
# Event / Queue。以下函数只在 A9 新增测试（T127/T128/T131–T136）中使用，
# 生产代码不依赖它们。子进程测试一律设 join 超时 + terminate 兜底，
# 不得留下僵尸子进程。
def _a9_steal_lock_file(store_dir, run_id, fencing):
    """工作进程/测试用：直接把锁文件换成他人锁（模拟接管/偷锁）。"""
    lock_path = os.path.join(store_dir, "claim.lock")
    with open(lock_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(
            {"owner_pid": os.getpid(), "run_id": run_id,
             "fencing": fencing,
             "acquired_at": _iso(datetime.now(CST)),
             "lease_expires": _iso(datetime.now(CST)
                                   + timedelta(seconds=120))},
            sort_keys=True))


def _a9_teardown_stealer_worker(store_dir, go_event, queue):
    """T127：等父进程收尾钩子信号后，在收尾中途偷锁并报告。"""
    go_event.wait(timeout=15)
    _a9_steal_lock_file(store_dir, "S23-RUN-OTHER", 999)
    queue.put(("stolen", os.getpid()))


def _a9_mutex_holder_worker(store_dir, queue, die_event):
    """T131：持互斥锁后等父进程指令（父进程直接发 SIGKILL，本进程不主动退出）。"""
    store = DiskClaimStore(store_dir)
    token = store._mutex_acquire(timeout=5.0)
    queue.put(("acquired", os.getpid(), token))
    die_event.wait(timeout=30)
    ok = store._mutex_release(token)
    queue.put(("released", os.getpid(), bool(ok)))


def _a14_claim_tmp_holder_worker(store_dir, queue, die_event, approval_id,
                                 lease_seconds, sleep_before_write):
    """T156/T157：取认领锁后写一个认领 .tmp 并保持 fd 打开（模拟正在
    执行的 claim_approval() 写一半认领记录），等父进程指令后释放。
    lease_seconds 由父进程指定（T156 用 120 保持 live；T157 用 2 并在
    sleep_before_write=3 后再写 .tmp，使锁进入 expired-live 时 .tmp
    仍在写入中）。"""
    store = DiskClaimStore(store_dir)
    store.LEASE_SECONDS = lease_seconds
    try:
        store.acquire_lock(E_RUN_ID)
    except StageRefused as exc:
        queue.put(("lock-failed", os.getpid(), repr(exc)))
        return
    if sleep_before_write:
        time.sleep(sleep_before_write)
    tmp_path = os.path.join(store.claims_dir, approval_id + ".tmp")
    content = json.dumps({"approval_id": approval_id, "run_id": E_RUN_ID,
                          "claimant_pid": os.getpid()},
                         sort_keys=True).encode("utf-8")
    fd = os.open(tmp_path, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content)
    except OSError:
        pass
    queue.put(("holding", os.getpid(), content))
    die_event.wait(timeout=30)
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        store.release_lock(E_RUN_ID)
    except Exception:  # noqa: BLE001
        pass
    queue.put(("released", os.getpid()))


def _a14_claim_racer_worker(store_dir, go_event, queue, approval_id):
    """T160：等父进程清扫钩子信号后，立即取认领锁并调 claim_approval()
    写认领记录（.tmp + fsync + os.replace），与父进程正在进行的
    _cleanup_stale_tmp_files() 竞争；报告认领完成时间（monotonic）。"""
    go_event.wait(timeout=15)
    store = DiskClaimStore(store_dir)
    try:
        store.acquire_lock(E_RUN_ID)
    except StageRefused as exc:
        queue.put(("lock-failed", os.getpid(), repr(exc)))
        return
    queue.put(("ready", os.getpid()))
    try:
        record = store.claim_approval(approval_id, E_RUN_ID, E_INSTANCE,
                                      E_NOW_IN_WINDOW)
    except StageRefused as exc:
        queue.put(("claim-failed", os.getpid(), repr(exc)))
        return
    queue.put(("claimed", os.getpid(), record, time.monotonic()))


def _a9_mutex_race_worker(store_dir, barrier, queue, release_event):
    """T128：4 个真实子进程同时回收同一个过期且持有者已死的互斥锁。
    获胜者持锁等父进程放行，其余须超时拒绝且不得删掉胜者的锁。"""
    store = DiskClaimStore(store_dir)
    try:
        barrier.wait(timeout=15)
    except Exception as exc:  # noqa: BLE001
        queue.put(("barrier-fail", os.getpid(), repr(exc)))
        return
    try:
        token = store._mutex_acquire(timeout=2.0)
    except StageRefused as exc:
        queue.put(("refused", os.getpid(), str(exc)))
        return
    except Exception as exc:  # noqa: BLE001
        queue.put(("error", os.getpid(), repr(exc)))
        return
    queue.put(("acquired", os.getpid(), token))
    release_event.wait(timeout=15)
    ok = store._mutex_release(token)
    queue.put(("released", os.getpid(), bool(ok)))


def _a9_renew_takeover_owner_worker(store_dir, barrier, go_event, queue,
                                   run_id, renew_delay=0.0):
    """T132/T136 续租方：本进程先取锁，租约过期后与接管方屏障会合竞争续租。
    renew_delay 只用于 T136（接管方先行 1 秒，测“接管后旧续租被拒绝”；
    真正的同时竞争由 T132 覆盖）。"""
    store = DiskClaimStore(store_dir)
    store.LEASE_SECONDS = 2
    try:
        store.acquire_lock(run_id)
    except StageRefused as exc:
        queue.put(("owner-acquire-refused", os.getpid(), str(exc)))
        return
    queue.put(("owner-acquired", os.getpid()))
    go_event.wait(timeout=15)
    try:
        barrier.wait(timeout=15)
    except Exception as exc:  # noqa: BLE001
        queue.put(("barrier-fail", os.getpid(), repr(exc)))
        return
    if renew_delay:
        time.sleep(renew_delay)
    try:
        fencing = store.renew_lease(run_id)
        queue.put(("renew-ok", os.getpid(), fencing))
    except StageRefused as exc:
        queue.put(("renew-refused", os.getpid(), str(exc)))
    except Exception as exc:  # noqa: BLE001
        queue.put(("error", os.getpid(), repr(exc)))


def _a9_renew_takeover_taker_worker(store_dir, barrier, go_event, queue,
                                   run_id):
    """T132/T136 接管方：模拟存活误判（Windows 下 OpenProcess 误判的
    Linux 模拟），租约过期后与续租方屏障会合竞争接管。"""
    store = DiskClaimStore(store_dir)
    store.LEASE_SECONDS = 2
    store._holder_alive = lambda pid: False
    queue.put(("takeover-ready", os.getpid()))
    go_event.wait(timeout=15)
    try:
        barrier.wait(timeout=15)
    except Exception as exc:  # noqa: BLE001
        queue.put(("barrier-fail", os.getpid(), repr(exc)))
        return
    try:
        ok = store.acquire_lock(run_id)
        queue.put(("takeover-ok" if ok else "takeover-false", os.getpid()))
    except StageRefused as exc:
        queue.put(("takeover-refused", os.getpid(), str(exc)))
    except Exception as exc:  # noqa: BLE001
        queue.put(("error", os.getpid(), repr(exc)))


def _a9_reclaim_enter_worker(store_dir, barrier, queue, idx):
    """T133：先回收过期互斥锁（取后即放），紧接着竞争进入 E 临界区。"""
    store = DiskClaimStore(store_dir)
    store.LEASE_SECONDS = 2
    run_id = "S23-RUN-RACE-%d" % idx
    try:
        barrier.wait(timeout=15)
    except Exception as exc:  # noqa: BLE001
        queue.put(("barrier-fail", os.getpid(), repr(exc)))
        return
    try:
        token = store._mutex_acquire(timeout=3.0)
        rel = store._mutex_release(token)
        queue.put(("mutex", os.getpid(), bool(rel)))
    except StageRefused as exc:
        queue.put(("mutex-refused", os.getpid(), str(exc)))
    try:
        ok = store.acquire_lock(run_id)
        queue.put(("e-ok" if ok else "e-false", os.getpid(), run_id))
    except StageRefused as exc:
        queue.put(("e-refused", os.getpid(), str(exc)))
    except Exception as exc:  # noqa: BLE001
        queue.put(("error", os.getpid(), repr(exc)))


def _a9_crash_holder_worker(store_dir, queue):
    """T134：持认领锁后立即自杀（SIGKILL），锁文件残留供父进程恢复。"""
    store = DiskClaimStore(store_dir)
    store.LEASE_SECONDS = 2
    store.acquire_lock("S23-RUN-CRASH")
    queue.put(("locked", os.getpid()))
    # 先等 Queue 后台投递线程把消息刷进管道，再自杀——否则 SIGKILL
    # 会在消息落地前杀死本进程，父进程收不到 "locked"（首跑 T134 即因此
    # 报 Empty，不是设计问题；这是 multiprocessing.Queue 的已知语义）。
    queue.close()
    queue.join_thread()
    os.kill(os.getpid(), signal.SIGKILL)


def _a9_release_race_worker(store_dir, acquired_event, go_event, queue):
    """T135：取互斥锁后等父进程替换锁文件，再按旧身份释放（须返回 False）。"""
    store = DiskClaimStore(store_dir)
    token = store._mutex_acquire(timeout=5.0)
    queue.put(("acquired", os.getpid(), token))
    acquired_event.set()
    go_event.wait(timeout=15)
    ok = store._mutex_release(token)
    queue.put(("release", os.getpid(), bool(ok)))



def _a10_p1_worker(store_dir, config_path, queue):
    """T139：第一进程（真实子进程）完整执行一次 E（慢操作约 3 秒），
    期间父进程以第二进程身份尝试并发执行。工作函数内自建审批与期望
    上下文（与父进程同一 approval_id / run_id；认领记录共享磁盘存储）。"""
    try:
        store = DiskClaimStore(store_dir)
        approval = make_signed_e_approval(run_id=E_RUN_ID)
        logger = make_logger()

        def _slow(name):
            def _do():
                time.sleep(0.6)
            _do.__name__ = name
            return _do

        run = MockScriptRun(FakeTransport(), logger, mode="wal-restore",
                            d_marker=make_d_pass_marker(),
                            e_approval=approval,
                            expected=_expected_from_approval(approval),
                            now=E_NOW_IN_WINDOW,
                            trust=_a6_test_trust(),
                            enforce_trust_root=True,
                            claim_store=store,
                            config_path=config_path)
        queue.put(("p1-started", os.getpid()))
        res = run.run_stage_e(
            "wal-restore", make_d_pass_marker(), approval,
            _expected_from_approval(approval), E_NOW_IN_WINDOW,
            e_ops=[_slow(n) for n in E_OPERATIONS])
        queue.put(("p1-done", os.getpid(), res, run.config_restore_writes))
    except Exception as exc:  # noqa: BLE001
        queue.put(("p1-failed", os.getpid(), repr(exc)))


def _a11_mutex_contender_worker(store_dir, go_event, queue):
    """T144：独立子进程竞争方——等父进程信号后，在父进程持有互斥锁的
    临界区内尝试 _mutex_acquire(timeout=0.5)，必须超时拒绝；绝不进入
    临界区。结果经 Queue 回报父进程。"""
    try:
        if not go_event.wait(timeout=15):
            queue.put(("no-go", os.getpid()))
            return
        store = DiskClaimStore(store_dir)
        try:
            token = store._mutex_acquire(timeout=0.5)
        except StageRefused:
            queue.put(("refused", os.getpid()))
            return
        store._mutex_release(token)
        queue.put(("acquired", os.getpid()))
    except Exception as exc:  # noqa: BLE001
        queue.put(("failed", os.getpid(), repr(exc)))


def main():
    print("S23 A14 修订版纯模拟：recover() .tmp 并发安全、认领锁与接管意向短写检测")
    print("时间：%s CST；Python：%s；范围：纯模拟，不触网、不启动服务"
          % (datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"),
             sys.version.split()[0]))
    print("依据：快照源码（提交 724910d8）；假凭据仅为占位符；"
          "以下输出已脱敏，不含凭据原文。")
    print("范围声明：本模拟只建模登录 + overview 与 D/E 入口门禁、"
          "公钥信任根验证、审批原子认领、锁覆盖整个模拟 E 操作、续租与"
          "接管原子互斥（共享互斥锁）、E 安全收尾控制流（成功/失败/异常"
          "三路）、水位追加式历史链接入 E 主流程与 run_id 分支、锁获取失败"
          "四态收尾、配置恢复互斥原子写入、初始化异常全覆盖、互斥锁释放结果检查、"
          "独立子进程临界区竞争、锁文件创建残留清理、互斥锁创建写入残留清理与"
          "互斥锁统一释放结果处理、互斥锁短写检测、recover() 互斥锁安全门、"
          "recover() .tmp 并发安全清扫、认领锁与接管意向短写检测，不建模"
          "WAL/备份/恢复的真实执行；D/E 各有各的批，不自动跨越。"
          "模拟建模的是 MockScriptRun，不是真实修改后的脚本；"
          "161/161 不能升级为真实脚本安全验收通过。")
    print("-" * 70)
    buf = io.StringIO()
    with redirect_stdout(buf):
        results = run_tests()
    captured = buf.getvalue()
    # T13：运行输出全文不含凭据原文，也不含测试私钥（测试私钥只存内存，
    # 永不打印；此处逐项核对输出文本）。
    t13_ok = (FAKE_TOKEN not in captured
              and _KAI_TEST_SK.hex() not in captured
              and _GT_TEST_SK.hex() not in captured
              and _ATK_TEST_SK.hex() not in captured
              and _ROT_KAI_SK.hex() not in captured
              and _ROT_GT_SK.hex() not in captured)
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
