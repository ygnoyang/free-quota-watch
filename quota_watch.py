#!/usr/bin/env python3
"""免费 AI 额度巡检台 —— 零依赖标准库实现。

真实同步是核心，手动标记只是补充。能拿到官方接口的渠道就去实测余额；
拿不到的渠道老实标「仅直达」或「规则推算」，绝不编数字。

红线：不存账号密码 / 不模拟登录 / 不读浏览器登录态 / 不绕验证码 /
不自动签到 / 请求只发往用户自己填的地址 / 不编 URL 和数字。

密钥只放本地 config.local.json（已被 .gitignore 忽略），绝不进仓库。
"""

import argparse
import hashlib
import hmac
import html
import http.server
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone

VERSION = "1.0.0"  # 全项目唯一版本号；页面页脚与报告均引用此常量
DEFAULT_CONFIG = "config.example.json"
DEFAULT_LOCAL_CONFIG = "config.local.json"
DEFAULT_STATE = "state.json"
DEFAULT_MD = "report.md"
DEFAULT_HTML = "report.html"
DEFAULT_PORT = 8765  # 高位端口；被占用时向后顺延（桌面模式专用）
HTTP_TIMEOUT = 10
# NAS 模式固定端口：不做顺延，端口被占用直接报错，免得和 NAS 端口映射对不上。
NAS_PORT = 8766
NAS_DATA_DIR_ENV = "QUOTA_WATCH_DATA_DIR"
NAS_MODE_ENV = "QUOTA_WATCH_NAS"
ADMIN_COOKIE = "qw_admin"
ADMIN_SESSION_SECONDS = 86400       # 管理员会话 24 小时
ADMIN_FAIL_DELAY = 0.25             # 每次失败固定延迟， slows down 暴力猜口令
ADMIN_MAX_FAILURES = 5              # 连续失败 5 次后锁定
ADMIN_LOCK_SECONDS = 30             # 锁定 30 秒
ADMIN_PBKDF2_ROUNDS = 200000        # 加盐哈希迭代次数
ADMIN_MIN_PASSWORD_LEN = 6
INIT_CODE_LEN = 12                  # 一次性初始化码位数

# 本机主机名（本机模式只认这些 Host；局域网模式在本机名之外再放行本机局域网 IP）
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
ACCESS_COOKIE = "qw_access"
# 8 位字母数字临时验证码，约 40 位熵（32^8 ≈ 1.1 万亿），既短到能手输又足够随机。
# 去掉 I / O / 0 / 1 等易混字符，避免手机上抄错。
ACCESS_CODE_LEN = 8
ACCESS_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
# 开机自动启动：Windows 用户启动文件夹里的快捷方式名，指向本目录的启动脚本。
AUTOSTART_LNK_NAME = "免费AI额度巡检台.lnk"
AUTOSTART_BAT_NAME = "启动巡检台.bat"
AUTOSTART_DIR_ENV = "QUOTA_WATCH_STARTUP_DIR"   # 仅测试/高级用户注入启动文件夹用
AUTOSTART_UNSUPPORTED_MSG = "当前系统不支持开机自动启动，仅 Windows 桌面版可用。"
PUSH_API_BASE = "https://sctapi.ftqq.com"
# Server 酱官网（配置页直达按钮）：仅白名单公开地址，不写入任何密钥。
SERVERCHAN_CONSOLE_URL = "https://sct.ftqq.com"
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# 超额政策 -> (风险等级, 风险说明)
RISK_MAP = {
    "报错不扣费": ("低", "超额报错，不扣费"),
    "部分扣费": ("中", "超额部分情况可能扣费，请留意用量"),
    "可能扣费": ("高", "超额可能扣费，请留意用量"),
    "未知": ("未知", "官方规则未明确，建议自行核对"),
}

# 数据来源三选一（报告里每渠道必标其一）
SOURCE_API = "接口实测同步"
SOURCE_ESTIMATE = "规则推算"
SOURCE_DIRECT = "仅直达"

# 四类适配器在响应里可能出现的字段名（防御式解析，找不到就报同步失败）
NEWAPI_REMAIN_KEYS = (
    "remaining", "balance", "remain", "available_balance", "left",
    "credit", "quota_remaining", "remain_quota",
)
NEWAPI_USED_KEYS = (
    "used", "used_quota", "consumed", "total_used", "quota_used",
)


class _NullStream:
    """pythonw 无控制台时的空输出流：任何写/刷操作都静默成功。"""

    def write(self, *args, **kwargs):
        return 0

    def flush(self, *args, **kwargs):
        return None

    def isatty(self):
        return False

    def fileno(self):
        return -1

    def close(self):
        return None


def _ensure_std_streams():
    """pythonw 下 sys.stdout / sys.stderr 可能为 None，替换成空流避免写日志/提示时崩溃。

    桌面模式用 pythonw 启动后没有控制台，serve 里的 print（含 flush=True）以及
    argparse 的错误输出都不能依赖真实终端；这里在入口处统一兜底，CLI 行为不变。

    另：Windows 英文环境/CI 重定向时 stdout 默认 cp1252，中文 print 会抛
    UnicodeEncodeError（GitHub Actions windows-latest 实测）；统一切 UTF-8，
    errors="replace" 兜底，绝不因控制台编码崩掉命令本身。
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            setattr(sys, name, _NullStream())
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass  # 已关闭/被替换的流不强求，print 自身的错误不掩盖业务错误


class SyncError(Exception):
    """同步失败：用于区分「未配置」与「请求/解析出错」。"""


@dataclass
class BalanceResult:
    """fetch_balance 的统一结构化返回。

    ok         是否成功拿到真实数据
    remaining  剩余额度（数字或 None）
    used       已用额度（数字或 None）
    unit       单位
    source     适配器标识（newapi/openai/cloudflare/modelscope）
    synced_at  同步时间（ISO8601，成功时填写）
    error      错误信息（失败时填写）
    detail     补充描述（如硬上限、今日已用）
    """
    ok: bool
    remaining: object = None
    used: object = None
    unit: str = ""
    source: str = ""
    synced_at: str = ""
    error: str = ""
    detail: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, raw):
        raw = raw or {}
        return cls(
            ok=bool(raw.get("ok")),
            remaining=raw.get("remaining"),
            used=raw.get("used"),
            unit=raw.get("unit") or "",
            source=raw.get("source") or "",
            synced_at=raw.get("synced_at") or "",
            error=raw.get("error") or "",
            detail=raw.get("detail") or "",
        )


# 产品级样式：移动优先、卡片布局、深浅双主题、无外部资源（内联 CSS + 系统字体）。
# 正文至少 16px；按钮触控高度 48px（≥44px 推荐值）；窄屏不横向溢出。
# 状态色：已领绿 / 未领橙红；扣费风险 低绿、中琥珀、高红、未知灰。
HTML_CSS = """*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth}
:root{color-scheme:light;
--bg:#eef2f7;--bg2:#f7f9fc;--surface:#fff;--surface-soft:#f4f7fb;
--ink:#1b2430;--ink-soft:#5c6b7f;--line:#e2e8f0;
--brand:#2f6fed;--brand-2:#1b45bd;--brand-ink:#fff;
--hero-from:#2f6fed;--hero-to:#1b45bd;--hero-ink:#fff;
--shadow:0 1px 2px rgba(16,24,40,.04),0 8px 24px rgba(16,24,40,.06);
--shadow-hi:0 2px 4px rgba(16,24,40,.06),0 14px 30px rgba(16,24,40,.1);
--ok-bg:#e7f6ed;--ok-ink:#12734a;--ok-line:#b7e4cb;
--claim-bg:#fff0e8;--claim-ink:#b4461a;--claim-line:#fbd0b8;
--low-bg:#e7f6ed;--low-ink:#12734a;--low-line:#b7e4cb;
--mid-bg:#fff4d6;--mid-ink:#8a5a00;--mid-line:#f6dd97;
--high-bg:#fdecec;--high-ink:#b42318;--high-line:#f6c5c2;
--unk-bg:#eef1f5;--unk-ink:#53637a;--unk-line:#dbe2ec}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;
--bg:#0e1420;--bg2:#131c2b;--surface:#182334;--surface-soft:#1e2b40;
--ink:#e8eef7;--ink-soft:#9aabc2;--line:#2b3a50;
--brand:#5b93ff;--brand-2:#3f7ae6;--brand-ink:#08101f;
--hero-from:#1d3a86;--hero-to:#14224a;--hero-ink:#eaf2ff;
--shadow:0 1px 2px rgba(0,0,0,.3),0 8px 24px rgba(0,0,0,.34);
--shadow-hi:0 2px 6px rgba(0,0,0,.4),0 14px 30px rgba(0,0,0,.5);
--ok-bg:#10362a;--ok-ink:#5ee0a0;--ok-line:#1d5c43;
--claim-bg:#3a2114;--claim-ink:#ffab73;--claim-line:#6b3a1e;
--low-bg:#10362a;--low-ink:#5ee0a0;--low-line:#1d5c43;
--mid-bg:#3a2f10;--mid-ink:#ffd079;--mid-line:#6b5520;
--high-bg:#3d1a1c;--high-ink:#ff9b93;--high-line:#6e2a2c;
--unk-bg:#232f42;--unk-ink:#aebdd2;--unk-line:#38485f}}
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;
font-size:16px;line-height:1.65;color:var(--ink);margin:0;padding:0 1rem 3rem;min-height:100vh;
background:linear-gradient(160deg,var(--bg) 0%,var(--bg2) 100%);background-attachment:fixed}
.wrap{max-width:720px;margin:0 auto}
.hero{margin:1.2rem 0 1.4rem;padding:1.5rem 1.3rem;border-radius:18px;
background:linear-gradient(135deg,var(--hero-from),var(--hero-to));color:var(--hero-ink);
box-shadow:var(--shadow-hi)}
.hero-top{display:flex;align-items:center;justify-content:space-between;gap:.75rem}
.hero h1{font-size:1.55rem;line-height:1.3;margin:0;font-weight:800;letter-spacing:.02em}
.kicker{font-size:.7rem;font-weight:800;letter-spacing:.16em;text-transform:uppercase;
padding:.3rem .55rem;border:1px solid currentColor;border-radius:999px;opacity:.8;white-space:nowrap}
.hero-date{margin:.6rem 0 1.1rem;font-size:.95rem;opacity:.9}
.progress-head{display:flex;justify-content:space-between;align-items:baseline;
font-size:.92rem;opacity:.95;margin-bottom:.4rem}
.progress-head strong{font-size:1.15rem}
.progress-track{height:9px;border-radius:999px;background:rgba(255,255,255,.28);overflow:hidden}
.progress-fill{display:block;height:100%;border-radius:999px;background:#fff;
box-shadow:0 0 0 1px rgba(0,0,0,.04);transition:width .4s ease}
.notice{background:var(--surface);border:1px solid var(--line);border-radius:14px;
padding:.9rem 1rem;box-shadow:var(--shadow);margin:0 0 .4rem}
.notice p{margin:.2rem 0;font-size:.92rem;color:var(--ink-soft)}
.notice strong{color:var(--ink)}
.section-title{display:flex;align-items:center;gap:.6rem;font-size:1.15rem;
font-weight:800;margin:1.9rem .15rem .95rem}
.section-title:before{content:"";width:4px;height:1.1em;border-radius:4px;
background:linear-gradient(var(--brand),var(--brand-2))}
.hint{margin:-.5rem .15rem .9rem;color:var(--ink-soft);font-size:.94rem}
.grid{display:grid;grid-template-columns:1fr;gap:1rem}
@media (min-width:560px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
.card{background:var(--surface);border:1px solid var(--line);border-radius:16px;
padding:1.1rem;box-shadow:var(--shadow);transition:transform .18s ease,box-shadow .18s ease}
.card:hover{transform:translateY(-2px);box-shadow:var(--shadow-hi)}
.card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:.5rem;margin-bottom:.7rem}
.card h3{font-size:1.08rem;line-height:1.35;margin:0;font-weight:700}
.card-tags{display:flex;flex-wrap:wrap;gap:.45rem;margin:0 0 .95rem}
.badge{display:inline-flex;align-items:center;gap:.35rem;padding:.28rem .7rem;
border-radius:999px;font-size:.88rem;font-weight:700;line-height:1.25;
border:1px solid transparent;white-space:nowrap}
.badge:before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.badge-claimed{background:var(--ok-bg);color:var(--ok-ink);border-color:var(--ok-line)}
.badge-unclaimed{background:var(--claim-bg);color:var(--claim-ink);border-color:var(--claim-line)}
.risk-low{background:var(--low-bg);color:var(--low-ink);border-color:var(--low-line)}
.risk-medium{background:var(--mid-bg);color:var(--mid-ink);border-color:var(--mid-line)}
.risk-high{background:var(--high-bg);color:var(--high-ink);border-color:var(--high-line)}
.risk-unknown{background:var(--unk-bg);color:var(--unk-ink);border-color:var(--unk-line)}
.source-api{background:var(--ok-bg);color:var(--ok-ink);border-color:var(--ok-line)}
.source-estimate{background:var(--mid-bg);color:var(--mid-ink);border-color:var(--mid-line)}
.source-direct{background:var(--unk-bg);color:var(--unk-ink);border-color:var(--unk-line)}
.source-failed{background:var(--high-bg);color:var(--high-ink);border-color:var(--high-line)}
.btn-row{display:flex;flex-direction:column;gap:.65rem}
@media (min-width:560px){.btn-row{flex-direction:row;flex-wrap:wrap}}
.btn{display:flex;align-items:center;justify-content:center;gap:.4rem;flex:1 1 160px;
min-height:48px;padding:.7rem 1rem;border-radius:12px;font-size:1.05rem;font-weight:700;
text-decoration:none;text-align:center;color:var(--brand-ink);
background:linear-gradient(135deg,var(--brand),var(--brand-2));
box-shadow:0 4px 14px rgba(37,99,235,.28);transition:transform .12s ease,filter .12s ease}
.btn:after{content:"↗";font-size:1rem;opacity:.9}
.btn:hover{filter:brightness(1.07)}
.btn:active{transform:translateY(1px)}
.btn:focus-visible{outline:3px solid var(--brand);outline-offset:2px}
.btn.btn-secondary{flex:0 1 auto;background:var(--surface-soft);color:var(--ink);
border:1px solid var(--line);box-shadow:none}
.btn.btn-secondary:after{content:none}
.muted{color:var(--ink-soft);font-size:.95rem}
.detail-list{margin:0}
.detail-list>div{display:flex;gap:.9rem;padding:.55rem 0;border-bottom:1px dashed var(--line)}
.detail-list>div:first-child{padding-top:0}
.detail-list>div:last-child{border-bottom:none}
.detail-list dt{flex:0 0 5em;color:var(--ink-soft);font-size:.92rem}
.detail-list dd{margin:0;flex:1;font-size:.98rem;overflow-wrap:anywhere}
.balance-line{margin:.2rem 0 .6rem;font-size:1.02rem;font-weight:700}
.balance-line .num{color:var(--brand)}
.sync-error{margin:.6rem 0 0;padding:.7rem .85rem;border-radius:10px;
background:var(--high-bg);color:var(--high-ink);border:1px solid var(--high-line);font-size:.92rem}
.legend{display:flex;flex-wrap:wrap;gap:.5rem .9rem;margin:.9rem .15rem 0;
font-size:.85rem;color:var(--ink-soft)}
.legend span{display:inline-flex;align-items:center;gap:.35rem}
.legend i{width:9px;height:9px;border-radius:50%;display:inline-block}
.legend .ok{background:var(--ok-ink)}
.legend .claim{background:var(--claim-ink)}
.legend .low{background:var(--low-ink)}
.legend .mid{background:var(--mid-ink)}
.legend .high{background:var(--high-ink)}
.legend .unk{background:var(--unk-ink)}
.foot{margin:2.2rem .15rem 0;text-align:center;color:var(--ink-soft);font-size:.85rem}
@media (prefers-reduced-motion:reduce){*{transition:none!important;scroll-behavior:auto!important}}"""

# 本地巡检台页面在报告样式之上追加的交互样式（同样零外部资源）。
APP_CSS = """
.toolbar{display:flex;flex-wrap:wrap;gap:.6rem;margin:0 0 1rem}
.tool-btn{flex:1 1 140px;min-height:48px;padding:.7rem 1rem;border-radius:12px;
border:1px solid var(--line);background:var(--surface);color:var(--ink);
font-size:1rem;font-weight:700;cursor:pointer;box-shadow:var(--shadow);text-decoration:none;
display:flex;align-items:center;justify-content:center}
.tool-btn.primary{background:linear-gradient(135deg,var(--brand),var(--brand-2));
color:var(--brand-ink);border-color:transparent}
.tool-btn:active{transform:translateY(1px)}
.tool-btn:focus-visible,.action-btn:focus-visible{outline:3px solid var(--brand);outline-offset:2px}
.msg{padding:.8rem 1rem;border-radius:12px;margin:0 0 1rem;background:var(--surface);
border:1px solid var(--line);font-size:.95rem}
.msg.bad{background:var(--high-bg);color:var(--high-ink);border-color:var(--high-line)}
.msg.good{background:var(--ok-bg);color:var(--ok-ink);border-color:var(--ok-line)}
.badge-unconfigured{background:var(--mid-bg);color:var(--mid-ink);
border-color:var(--mid-line);border-style:dashed}
.card-actions{margin-top:.9rem}
.action-btn{width:100%;min-height:48px;padding:.7rem 1rem;border-radius:12px;
border:1px solid var(--line);background:var(--surface-soft);color:var(--ink);
font-size:1rem;font-weight:700;cursor:pointer}
.action-btn.done{background:var(--ok-bg);color:var(--ok-ink);border-color:var(--ok-line)}
.field{margin:0 0 1.1rem}
.field label{display:block;font-weight:700;margin:0 0 .25rem}
.field-help{margin:0 0 .3rem;font-size:.88rem;color:var(--ink-soft)}
.field-status{margin:0 0 .4rem;font-size:.9rem;font-weight:700;color:var(--brand)}
.field input{width:100%;min-height:48px;padding:.65rem .8rem;border-radius:10px;
border:1px solid var(--line);background:var(--bg2);color:var(--ink);font-size:1rem}
.danger-btn{min-height:48px;padding:.6rem 1rem;border-radius:12px;border:1px solid var(--high-line);
background:var(--high-bg);color:var(--high-ink);font-weight:700;cursor:pointer}
/* 新手引导（本机首次，可跳过） */
.onboarding{border:2px solid var(--brand);background:var(--surface-soft)}
.onboarding .card-head h3{color:var(--brand)}
.onb-step p{margin:.35rem 0;font-size:.98rem}
.onb-step strong{color:var(--brand)}
.onb-progress{font-size:.85rem;color:var(--ink-soft);margin:0 0 .5rem}
/* 渠道清单管理（仅本机） */
.chan-row{display:flex;align-items:center;justify-content:space-between;gap:.6rem;
padding:.55rem 0;border-bottom:1px dashed var(--line)}
.chan-row:last-child{border-bottom:none}
.chan-row .chan-name{font-weight:700;overflow-wrap:anywhere}
.chan-row .chan-note{font-size:.85rem;color:var(--ink-soft);margin:.15rem 0 0}
.chan-row .danger-btn{min-height:40px;padding:.35rem .7rem;font-size:.9rem}
.chan-actions{display:flex;gap:.5rem;flex:0 0 auto;align-items:center;flex-wrap:wrap}
/* 配置页「控制台直达」：官方外链，新窗口打开 */
.console-direct{flex:0 1 auto;min-height:40px;padding:.35rem .7rem;font-size:.9rem;
font-weight:700;text-decoration:none;display:inline-flex;align-items:center;
justify-content:center;border-radius:12px;border:1px solid var(--line);
background:var(--surface-soft);color:var(--ink);white-space:nowrap}
.console-direct:after{content:"↗";font-size:.9rem;margin-left:.25rem;opacity:.85}
.console-direct:focus-visible{outline:3px solid var(--brand);outline-offset:2px}
"""

# 页面配置区的四个「配置槽位」。builtin=True 表示渠道已在 config.example.json 里，
# 填好密钥后命令行 sync 也能直接用；builtin=False 表示自建/中转，填好后由本地服务
# 加入巡检列表，保存后点「同步余额」即可生效。字段说明只用公开常识，不编 URL。
# 字段结构：(键, 中文名, 是否密钥, 中文说明/去哪拿)
WEB_CONFIG_TARGETS = [
    {
        "key": "魔搭 ModelScope", "name": "魔搭 ModelScope",
        "adapter": "modelscope", "adapter_label": "魔搭 ModelScope", "builtin": True,
        "purpose": "绑上后，点「同步余额」能读到你的魔粒真实剩余，不用每天自己去控制台数。",
        "no_bind": "不绑也能用：提醒和签到直达照常，只是这个渠道显示「仅直达」，不显示真实数字。",
        "fields": [
            ("token", "访问令牌", True,
             "在该平台控制台的 API 令牌/密钥页面创建，用于读取魔粒余额。"),
        ],
    },
    {
        "key": "Cloudflare Workers AI", "name": "Cloudflare Workers AI",
        "adapter": "cloudflare", "adapter_label": "Cloudflare Workers AI", "builtin": True,
        "purpose": "绑上后，点「同步余额」能读到今天用了多少 Neurons、还剩多少。",
        "no_bind": "不绑也能用：提醒和控制台直达照常，只是不显示真实余额。",
        "fields": [
            ("account_id", "账户 ID", False,
             "在 Cloudflare 控制台的账户页面可查看 Account ID（不是密码）。"),
            ("token", "只读分析令牌", True,
             "在该平台控制台的 API 令牌/密钥页面创建，只需授予读取分析/Workers AI 的权限。"),
        ],
    },
    {
        "key": "New API（自建网关）", "name": "New API（自建网关）",
        "adapter": "newapi", "adapter_label": "New API / 自建网关", "builtin": False,
        "purpose": "绑上后，把你自建网关的渠道余额同步进来，和其他渠道一起集中看。",
        "no_bind": "不绑也能用：不填地址这个渠道就不出现在巡检列表，提醒和直达不受影响。",
        "fields": [
            ("base", "站点地址", False,
             "你自己搭建的 New API 站点完整地址，须以 http:// 或 https:// 开头；不确定BasePath时留控制台显示的地址。"),
            ("admin_token", "管理员令牌", True,
             "在该平台控制台的 API 令牌/密钥页面创建，需有查看渠道的权限。"),
            ("new_api_user", "New-Api-User", False,
             "New API 面板里的用户 ID，作为请求头 New-Api-User 的值。"),
        ],
    },
    {
        "key": "OpenAI兼容中转", "name": "OpenAI兼容中转",
        "adapter": "openai", "adapter_label": "OpenAI 兼容中转", "builtin": False,
        "purpose": "绑上后，把你中转站的美元额度同步进来，和其他渠道一起集中看。",
        "no_bind": "不绑也能用：不填就不加入巡检列表，提醒和直达不受影响。",
        "fields": [
            ("base", "中转站地址", False,
             "你使用的 OpenAI 兼容中转站完整地址，须以 http:// 或 https:// 开头。"),
            ("token", "API 令牌", True,
             "在该平台控制台的 API 令牌/密钥页面创建。"),
        ],
    },
]


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def today_str(today=None):
    """把日期对象转成 YYYY-MM-DD；不传则用今天。"""
    return (today or date.today()).isoformat()


def parse_date(value):
    """解析 --date 参数；空值返回 None（表示用今天）。"""
    if not value:
        return None
    return date.fromisoformat(value)


def _now_iso():
    """带时区的同步时间，精确到秒。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _fmt_num(value):
    """数字转可读字符串；None 返回空串。"""
    if value is None:
        return ""
    try:
        text = ("%.4f" % float(value)).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)
    return text if text else "0"


# --------------------------------------------------------------------------
# 二维码（零依赖，纯标准库实现）
# --------------------------------------------------------------------------
# 依据 ISO/IEC 18004 的 QR 码规范实现的最小编码器：字节模式 + Reed-Solomon 纠错 +
# 掩码选优 + SVG 输出。算法为公开规范，不引入任何第三方包、不联网生成。
# 只需覆盖本项目的手机访问链接（几十字节），故码本表只列到版本 10。

# 每版本的纠错码字/块与块数（行=版本1..10，列=L/M/Q/H）
_QR_ECC_PER_BLOCK = {
    "L": [7, 10, 15, 20, 26, 18, 20, 24, 30, 18],
    "M": [10, 16, 26, 18, 24, 16, 18, 22, 22, 26],
    "Q": [13, 22, 18, 26, 18, 24, 18, 22, 20, 24],
    "H": [17, 28, 22, 16, 22, 28, 26, 26, 24, 28],
}
_QR_NUM_BLOCKS = {
    "L": [1, 1, 1, 1, 1, 2, 2, 2, 2, 4],
    "M": [1, 1, 1, 2, 2, 4, 4, 4, 5, 5],
    "Q": [1, 1, 2, 2, 4, 4, 6, 6, 8, 8],
    "H": [1, 1, 2, 4, 4, 4, 5, 6, 8, 8],
}
_QR_FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}
_QR_ALIGN_POS = {
    1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30],
    6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46],
    10: [6, 28, 50],
}


def _qr_raw_data_modules(ver):
    """该版本除去功能图形后的数据模块总数（Nayuki 公式）。"""
    result = (16 * ver + 128) * ver + 64
    if ver >= 2:
        n = ver // 7 + 2
        result -= (25 * n - 10) * n - 55
        if ver >= 7:
            result -= 36
    return result


def _qr_total_codewords(ver):
    return _qr_raw_data_modules(ver) // 8


def _qr_capacity_data_codewords(ver, ec):
    return _qr_total_codewords(ver) - _QR_ECC_PER_BLOCK[ec][ver - 1] * _QR_NUM_BLOCKS[ec][ver - 1]


def _qr_count_bits(ver):
    """字节模式字符计数指示位宽：版本 1-9 为 8 位，版本 10-26 为 16 位。"""
    return 8 if ver <= 9 else 16


def _qr_payload_bits(text, ver=1):
    """字节模式的初始比特串：模式 0100 + 字符数（按版本取位宽）+ UTF-8 字节。

    终止符与补齐由 _qr_make_codewords 负责。
    """
    data = str(text).encode("utf-8")
    bits = "0100" + format(len(data), "0%db" % _qr_count_bits(ver))
    for b in data:
        bits += format(b, "08b")
    return bits


def _qr_select_version(text, ec):
    """按字节模式所需比特数选择最小可用版本（1-10，不写死计数位宽）。"""
    data_len = len(str(text).encode("utf-8"))
    for ver in range(1, 11):
        need = 4 + _qr_count_bits(ver) + data_len * 8
        if need <= _qr_capacity_data_codewords(ver, ec) * 8:
            return ver
    raise ValueError("链接过长，二维码无法编码（版本 1-10 容量不足）")


def _qr_make_codewords(bits, data_capacity):
    """把比特串切成数据码字，按字节模式规则补 0xEC/0x11。"""
    padded = bits
    if len(padded) < data_capacity * 8:
        padded += "0" * min(4, data_capacity * 8 - len(padded))
    padded += "0" * ((-len(padded)) % 8)
    words = [int(padded[i:i + 8], 2) for i in range(0, len(padded), 8)]
    pad = 0xEC
    while len(words) < data_capacity:
        words.append(pad)
        pad = 0xEC if pad == 0x11 else 0x11
    return words[:data_capacity]


def _qr_gf_mul(x, y):
    """GF(256) 乘法，本原多项式 0x11D。"""
    z = 0
    for i in range(7, -1, -1):
        z = ((z << 1) ^ ((z >> 7) * 0x11D)) & 0xFF
        z ^= ((y >> i) & 1) * x
    return z


def _qr_rs_divisor(degree):
    """生成 Reed-Solomon 除数多项式（去掉最高次项的系数表）。"""
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for i in range(degree):
            result[i] = _qr_gf_mul(result[i], root)
            if i + 1 < degree:
                result[i] ^= result[i + 1]
        root = _qr_gf_mul(root, 2)
    return result


def _qr_rs_remainder(data, divisor):
    """计算纠错码字。"""
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result[0]
        result.pop(0)
        result.append(0)
        for i in range(len(divisor)):
            result[i] ^= _qr_gf_mul(divisor[i], factor)
    return result


def _qr_interleave(data_words, ec, ver):
    """按块切分数据码字、算纠错码字，再交错成最终码字序列。"""
    total = _qr_total_codewords(ver)
    ecc_per = _QR_ECC_PER_BLOCK[ec][ver - 1]
    num_blocks = _QR_NUM_BLOCKS[ec][ver - 1]
    data_per = total - ecc_per * num_blocks
    # 每块的数据码字数 = data_per // num_blocks，前 num_short 块短 1，其余块长 1。
    short_len = data_per // num_blocks
    num_short = num_blocks - (data_per % num_blocks)
    divisor = _qr_rs_divisor(ecc_per)

    data_blocks = []
    ecc_blocks = []
    pos = 0
    for i in range(num_blocks):
        length = short_len + (0 if i < num_short else 1)
        block = data_words[pos:pos + length]
        pos += length
        data_blocks.append(block)
        ecc_blocks.append(_qr_rs_remainder(block, divisor))

    result = []
    for i in range(short_len + 1):
        for block in data_blocks:
            if i < len(block):
                result.append(block[i])
    for i in range(ecc_per):
        for block in ecc_blocks:
            result.append(block[i])
    return result


def _qr_mask_fn(mask, x, y):
    """掩码判定：True 表示该模块颜色取反。x=列，y=行。"""
    if mask == 0:
        return (x + y) % 2 == 0
    if mask == 1:
        return y % 2 == 0
    if mask == 2:
        return x % 3 == 0
    if mask == 3:
        return (x + y) % 3 == 0
    if mask == 4:
        return (x // 3 + y // 2) % 2 == 0
    if mask == 5:
        return (x * y) % 2 + (x * y) % 3 == 0
    if mask == 6:
        return ((x * y) % 2 + (x * y) % 3) % 2 == 0
    return ((x + y) % 2 + (x * y) % 3) % 2 == 0


def _qr_format_bits(ec, mask):
    """BCH(15,5) 格式信息 + 0x5412 掩码。"""
    data = (_QR_FORMAT_BITS[ec] << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    return (((data << 10) | rem) ^ 0x5412) & 0x7FFF


def _qr_format_positions(n):
    """格式信息两份副本的 (bit, x, y) 坐标；固定深色模块由调用方单独处理。

    坐标顺序与 _qr_format_bits 的 bit i 一一对应，供占位与写入共用同一份定义。
    """
    pos = []
    for i in range(6):
        pos.append((i, 8, i))
    pos.append((6, 8, 7))
    pos.append((7, 8, 8))
    pos.append((8, 7, 8))
    for i in range(9, 15):
        pos.append((i, 14 - i, 8))
    for i in range(8):
        pos.append((i, n - 1 - i, 8))
    for i in range(8, 15):
        pos.append((i, 8, n - 15 + i))
    return pos


def _qr_version_positions(n):
    """版本信息两块区域的 (bit, x, y) 坐标（版本 7 及以上，18 位×两份）。"""
    pos = []
    for i in range(18):
        a = n - 11 + i % 3
        b = i // 3
        pos.append((i, a, b))
        pos.append((i, b, a))
    return pos


def _qr_penalty(modules, n):
    """标准 4 条惩罚规则，用于选最优掩码。"""
    score = 0
    # 规则 1：行/列连续同色 >=5
    for y in range(n):
        run, last = 0, None
        for x in range(n):
            cur = modules[y][x]
            if cur == last:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run, last = 1, cur
        if run >= 5:
            score += 3 + (run - 5)
    for x in range(n):
        run, last = 0, None
        for y in range(n):
            cur = modules[y][x]
            if cur == last:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run, last = 1, cur
        if run >= 5:
            score += 3 + (run - 5)
    # 规则 2：2x2 同色
    for y in range(n - 1):
        for x in range(n - 1):
            v = modules[y][x]
            if v == modules[y][x + 1] == modules[y + 1][x] == modules[y + 1][x + 1]:
                score += 3
    # 规则 3：类似定位图案的 1:1:3:1:1 序列
    pat = [True, False, True, True, True, False, True]
    for y in range(n):
        for x in range(n - 6):
            if modules[y][x:x + 7] == pat:
                score += 40
    for x in range(n):
        for y in range(n - 6):
            if [modules[y + i][x] for i in range(7)] == pat:
                score += 40
    # 规则 4：深色比例偏离 50%
    dark = sum(1 for row in modules for v in row if v)
    total = n * n
    k = (abs(dark * 20 - total * 10) + total - 1) // total - 1
    score += k * 10
    return score


def _qr_place_data(modules, func, all_bits, mask, n):
    """之字形放置数据比特（跳过第 6 列定时图案），返回 (modules, visits)。

    right 从 n-1 起每次减 2；right==6 时先减为 5 再放置，保证列对 5/4、3/2、1/0
    各被遍历一次且列 0 不漏。visits[y][x] 记录每个非功能模块被写入次数（正常为 1）。
    余数位（idx 超出 all_bits 的模块）以 0 填充并同样应用掩码。
    """
    visits = [[0] * n for _ in range(n)]
    idx = 0
    right = n - 1
    while right >= 1:
        if right == 6:
            right -= 1
        for vert in range(n):
            for j in range(2):
                x = right - j
                upward = ((right + 1) & 2) == 0
                y = (n - 1 - vert) if upward else vert
                if not func[y][x]:
                    visits[y][x] += 1
                    bit = (all_bits[idx] == "1") if idx < len(all_bits) else False
                    modules[y][x] = bit ^ _qr_mask_fn(mask, x, y)
                    idx += 1
        right -= 2
    return modules, visits


def _qr_build(text, ec, mask):
    """构造一个指定掩码的二维码矩阵，返回 (modules, is_function, version)。"""
    ver = _qr_select_version(text, ec)
    bits = _qr_payload_bits(text, ver)
    data_capacity = _qr_capacity_data_codewords(ver, ec)
    words = _qr_make_codewords(bits, data_capacity)
    codewords = _qr_interleave(words, ec, ver)
    all_bits = "".join(format(w, "08b") for w in codewords)

    n = ver * 4 + 17
    modules = [[False] * n for _ in range(n)]
    func = [[False] * n for _ in range(n)]

    def put(x, y, dark):
        if 0 <= x < n and 0 <= y < n:
            modules[y][x] = bool(dark)
            func[y][x] = True

    # 定位图案 + 分隔符
    for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                dist = max(abs(dx), abs(dy))
                put(cx + dx, cy + dy, dist != 2 and dist != 4)
    # 定时图案
    for i in range(8, n - 8):
        put(i, 6, i % 2 == 0)
        put(6, i, i % 2 == 0)
    # 对齐图案
    pos = _QR_ALIGN_POS[ver]
    for i in pos:
        for j in pos:
            if (i == 6 and j == 6) or (i == 6 and j == pos[-1]) or (i == pos[-1] and j == 6):
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    put(i + dx, j + dy, max(abs(dx), abs(dy)) != 1)

    # 预留格式信息与版本信息的功能模块：数据放置前先占位（func=True、值 0）。
    # 否则数据比特会写进这些格子，随后被真实格式/版本位覆盖而丢失码字，纠错救不回来。
    fmt_pos = _qr_format_positions(n)
    for _, x, y in fmt_pos:
        put(x, y, 0)
    put(8, n - 8, 0)  # 固定深色模块位置先占位
    ver_pos = _qr_version_positions(n) if ver >= 7 else []
    for _, x, y in ver_pos:
        put(x, y, 0)

    # 放置数据比特（右下起之字形，跳过功能模块）
    modules, _ = _qr_place_data(modules, func, all_bits, mask, n)

    # 格式信息（写入真实位，覆盖占位）
    fmt = _qr_format_bits(ec, mask)
    for i, x, y in fmt_pos:
        put(x, y, (fmt >> i) & 1)
    put(8, n - 8, True)  # 固定深色模块
    # 版本信息（版本 7 及以上，写入真实位覆盖占位）
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        vbits = (ver << 12) | rem
        for i, x, y in ver_pos:
            put(x, y, (vbits >> i) & 1)
    return modules, func, ver


def qr_encode(text, ec="M"):
    """编码字符串为二维码。返回含 version/size/modules/mask/payload_bits 的字典。

    modules 为布尔矩阵（True=深色）。测试据此校验尺寸、定位图案与内容编码。
    """
    if ec not in _QR_ECC_PER_BLOCK:
        raise ValueError("未知纠错等级：%s" % ec)
    best = None
    for mask in range(8):
        modules, func, ver = _qr_build(text, ec, mask)
        penalty = _qr_penalty(modules, len(modules))
        if best is None or penalty < best[0]:
            best = (penalty, modules, func, ver, mask)
    _, modules, _, ver, mask = best
    return {
        "version": ver,
        "size": len(modules),
        "modules": modules,
        "mask": mask,
        "ec": ec,
        "mode": "byte",
        "payload_bits": _qr_payload_bits(text, ver),
    }


def qr_svg(text, ec="M", border=4):
    """把二维码渲染成内联 SVG 字符串（白底黑块、无外部资源）。"""
    qr = qr_encode(text, ec)
    mods = qr["modules"]
    n = len(mods)
    span = n + border * 2
    segments = []
    for y, row in enumerate(mods):
        for x, dark in enumerate(row):
            if dark:
                segments.append("M%d %dh1v1h-1z" % (x + border, y + border))
    path = "".join(segments)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
        'width="256" height="256" shape-rendering="crispEdges" role="img" '
        'aria-label="手机访问二维码">'
        '<rect width="100%%" height="100%%" fill="#ffffff"/>'
        '<path d="%s" fill="#000000"/></svg>'
    ) % (span, span, path)


def load_config(path=DEFAULT_CONFIG):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    channels = data.get("channels", [])
    return channels if isinstance(channels, list) else []


def load_local_config(path=DEFAULT_LOCAL_CONFIG):
    """读取本地密钥文件；不存在时返回空字典，不影响报告生成。"""
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def load_state(path=DEFAULT_STATE):
    if not os.path.exists(path):
        return {"claimed": {}}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data.get("claimed"), dict):
        data["claimed"] = {}
    return data


def save_state(state, path=DEFAULT_STATE):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")


def _claimed_dates(value):
    """把某渠道的已领记录统一成日期列表（兼容单字符串与列表）。"""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return value
    return []


def is_claimed(state, channel_name, today=None):
    key = today_str(today)
    return key in _claimed_dates(state.get("claimed", {}).get(channel_name))


def mark_claimed(state, channel_name, today=None):
    key = today_str(today)
    claimed = state.setdefault("claimed", {})
    dates = list(_claimed_dates(claimed.get(channel_name)))
    if key not in dates:
        dates.append(key)
    claimed[channel_name] = dates
    return state


def grade_risk(overage_policy):
    return RISK_MAP.get(overage_policy, ("未知", "未识别的超额政策，建议自行核对"))


# --------------------------------------------------------------------------
# HTTP 与解析（可被测试 mock 的 urllib 层）
# --------------------------------------------------------------------------

class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """不跟随重定向：urllib 默认跳转时会原样带上 Authorization 头，
    接口若跳到别的域名，令牌就跟着走了。同步请求只认用户填的地址，
    遇到 3xx 直接报同步失败，由用户把 base 改成最终地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(req, timeout):
    opener = urllib.request.build_opener(_NoRedirectHandler)
    return opener.open(req, timeout=timeout)


def _http_json(url, method="GET", headers=None, data=None, timeout=HTTP_TIMEOUT):
    """发一个 JSON 请求并返回解析后的对象；任何异常转成 SyncError。"""
    headers = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        resp = _open(req, timeout)
    except urllib.error.HTTPError as exc:
        raise SyncError("HTTP %s" % exc.code)
    except Exception as exc:
        raise SyncError("请求失败：%s" % exc)
    try:
        raw = resp.read()
    finally:
        close = getattr(resp, "close", None)
        if close:
            close()
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception:
        raise SyncError("响应不是合法 JSON")


def _as_number(value):
    """把值转成浮点数；bool、非法字符串一律返回 None（不编数）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip().replace(",", ""))
        except ValueError:
            return None
    return None


def _first_number(mapping, keys):
    for key in keys:
        if isinstance(mapping, dict) and key in mapping:
            number = _as_number(mapping[key])
            if number is not None:
                return number
    return None


def _require_base(cfg):
    base = (cfg.get("base") or "").strip()
    if not base.startswith(("http://", "https://")):
        raise SyncError("未配置有效的 base 地址（请求只发往你填写的地址）")
    return base


def _require_str(cfg, key, label):
    value = cfg.get(key)
    text = "" if value is None else str(value).strip()
    if not text or text.startswith("REPLACE_ME"):
        raise SyncError("未配置%s" % label)
    return text


# --------------------------------------------------------------------------
# 四类适配器
# --------------------------------------------------------------------------

def _fetch_newapi(cfg):
    """New API：GET {base}/api/channel/，防御式解析余额/已用。"""
    base = _require_base(cfg)
    token = _require_str(cfg, "admin_token", "New API 管理员令牌")
    user = _require_str(cfg, "new_api_user", "New-Api-User")
    headers = {
        "Authorization": "Bearer %s" % token,
        "New-Api-User": user,
    }
    payload = _http_json(base.rstrip("/") + "/api/channel/", headers=headers)
    if isinstance(payload, dict) and payload.get("success") is False:
        raise SyncError("接口返回失败：%s" % (payload.get("message") or "无错误信息"))
    channels = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(channels, list):
        raise SyncError("响应结构异常：未找到渠道列表")

    want_id = cfg.get("channel_id")
    want_name = cfg.get("channel_name")
    picked = None
    if want_id is not None or want_name:
        for channel in channels:
            if not isinstance(channel, dict):
                continue
            if want_id is not None and str(channel.get("id")) == str(want_id):
                picked = channel
                break
            if want_name and channel.get("name") == want_name:
                picked = channel
                break
        if picked is None:
            raise SyncError("未在渠道列表中找到指定的渠道")
    else:
        # 默认取第一个含可识别余额/已用字段的渠道，不擅自汇总、不编数
        for channel in channels:
            if isinstance(channel, dict) and (
                _first_number(channel, NEWAPI_REMAIN_KEYS) is not None
                or _first_number(channel, NEWAPI_USED_KEYS) is not None
            ):
                picked = channel
                break
    if picked is None:
        raise SyncError("渠道列表中未找到含余额/已用字段的渠道（不编造数字）")

    remaining = _first_number(picked, NEWAPI_REMAIN_KEYS)
    used = _first_number(picked, NEWAPI_USED_KEYS)
    if remaining is None and used is None:
        raise SyncError("未识别到余额/已用字段，无法同步（不编造数字）")
    unit = cfg.get("unit") or "站点单位"
    return BalanceResult(
        ok=True, remaining=remaining, used=used, unit=unit,
        source="newapi", synced_at=_now_iso(),
    )


def _fetch_openai(cfg):
    """OpenAI 兼容余额：subscription 取上限，usage 取已用（单位分）。"""
    base = _require_base(cfg)
    token = cfg.get("token")
    headers = {"Authorization": "Bearer %s" % token} if token else {}
    root = base.rstrip("/")
    sub = _http_json(root + "/v1/dashboard/billing/subscription", headers=headers)
    usage = _http_json(root + "/v1/dashboard/billing/usage", headers=headers)
    hard = _as_number(sub.get("hard_limit_usd")) if isinstance(sub, dict) else None
    total = _as_number(usage.get("total_usage")) if isinstance(usage, dict) else None
    if hard is None:
        raise SyncError("订阅接口未返回有效 hard_limit_usd")
    if total is None:
        raise SyncError("用量接口未返回有效 total_usage")
    used_usd = total / 100.0
    remaining_usd = hard - used_usd
    return BalanceResult(
        ok=True, remaining=round(remaining_usd, 4), used=round(used_usd, 4),
        unit="USD", source="openai", synced_at=_now_iso(),
        detail="硬上限 %s USD，已用 %s USD" % (_fmt_num(hard), _fmt_num(used_usd)),
    )


def _extract_neurons(payload):
    """从 Cloudflare GraphQL 响应里取 totalNeurons；结构不对就报错。"""
    if not isinstance(payload, dict):
        raise SyncError("GraphQL 响应结构异常")
    if payload.get("errors"):
        raise SyncError("GraphQL 错误：%s" % payload["errors"])
    data = payload.get("data")
    if not isinstance(data, dict):
        raise SyncError("GraphQL 响应缺少 data")
    viewer = data.get("viewer")
    if not isinstance(viewer, dict):
        raise SyncError("GraphQL 响应缺少 viewer")
    accounts = viewer.get("accounts")
    if not isinstance(accounts, list):
        raise SyncError("GraphQL 响应缺少 accounts")
    if not accounts:
        return 0.0  # 账号无数据 = 今日未产生用量
    groups = accounts[0].get("aiInferenceAdaptiveGroups") if isinstance(accounts[0], dict) else None
    if not isinstance(groups, list):
        raise SyncError("GraphQL 响应缺少 aiInferenceAdaptiveGroups")
    if not groups:
        return 0.0  # 今日无推理调用
    total = None
    if isinstance(groups[0], dict) and isinstance(groups[0].get("sum"), dict):
        total = _as_number(groups[0]["sum"].get("totalNeurons"))
    if total is None:
        raise SyncError("未识别到 totalNeurons，无法同步（不编造数字）")
    return total


def _fetch_cloudflare(cfg):
    """Cloudflare Workers AI：GraphQL 查今日(UTC) totalNeurons。"""
    account_id = _require_str(cfg, "account_id", "Cloudflare Account ID")
    token = _require_str(cfg, "token", "Cloudflare 只读分析令牌")
    day = datetime.now(timezone.utc).date().isoformat()
    query = (
        'query { viewer { accounts(filter: {accountTag: "%s"}) { '
        'aiInferenceAdaptiveGroups(limit: 1, filter: {date: "%s"}) { '
        'sum { totalNeurons } } } } }'
    ) % (account_id, day)
    payload = _http_json(
        "https://api.cloudflare.com/client/v4/graphql",
        method="POST",
        headers={
            "Authorization": "Bearer %s" % token,
            "Content-Type": "application/json",
        },
        data={"query": query},
    )
    used = _extract_neurons(payload)
    remaining = 10000 - used
    return BalanceResult(
        ok=True, remaining=round(remaining, 4), used=round(used, 4),
        unit="Neurons", source="cloudflare", synced_at=_now_iso(),
        detail="今日(UTC, %s)已用 %s Neurons，日额度 10000" % (day, _fmt_num(used)),
    )


def _fetch_modelscope(cfg):
    """魔搭：GET 官方 OpenAPI，取 data.available_balance。"""
    token = _require_str(cfg, "token", "魔搭访问令牌")
    payload = _http_json(
        "https://www.modelscope.cn/openapi/v1/magicubes/balance",
        headers={"Authorization": "Bearer %s" % token},
    )
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise SyncError("响应缺少 data 字段")
    remaining = _as_number(data.get("available_balance"))
    if remaining is None:
        raise SyncError("未识别到 available_balance，无法同步（不编造数字）")
    unit = cfg.get("unit") or "魔粒"
    return BalanceResult(
        ok=True, remaining=remaining, used=None, unit=unit,
        source="modelscope", synced_at=_now_iso(),
    )


def fetch_balance(channel_config):
    """统一接口：按适配器类型拉取余额，永远返回结构化结果，不抛异常。

    channel_config 至少含 adapter 字段；其余字段由调用方把渠道配置与
    本地密钥（config.local.json）合并后传入。
    """
    adapter = (channel_config.get("adapter") or "").strip()
    if not adapter:
        return BalanceResult(ok=False, error="未配置适配器")
    try:
        if adapter == "newapi":
            return _fetch_newapi(channel_config)
        if adapter == "openai":
            return _fetch_openai(channel_config)
        if adapter == "cloudflare":
            return _fetch_cloudflare(channel_config)
        if adapter == "modelscope":
            return _fetch_modelscope(channel_config)
        return BalanceResult(ok=False, error="未知适配器：%s" % adapter)
    except SyncError as exc:
        return BalanceResult(ok=False, error=str(exc))
    except Exception as exc:
        return BalanceResult(ok=False, error="同步异常：%s" % exc)


def _is_unconfigured(result):
    return result.error.startswith("未配置")


# --------------------------------------------------------------------------
# 数据来源标注（三选一）
# --------------------------------------------------------------------------

def describe_source(channel, state, today=None):
    """返回 (label, remaining_text, synced_at, error, failed)。

    - 同步成功：接口实测同步 + 真实剩余 + 同步时间
    - 同步失败：降级为较低来源，带错误提示，不显示真实剩余（不假装成功）
    - 未同步/未配置：按手动标记或渠道默认来源标注
    """
    name = channel["name"]
    raw = (state.get("sync") or {}).get(name)
    result = BalanceResult.from_dict(raw) if raw else None
    default = channel.get("source", "direct")

    if result and result.ok:
        rem = _fmt_num(result.remaining)
        rem_text = ("%s %s" % (rem, result.unit)).strip() if rem else "—"
        return (SOURCE_API, rem_text, result.synced_at, "", False)

    if result and not result.ok and not _is_unconfigured(result):
        label = SOURCE_ESTIMATE if default == "estimate" else SOURCE_DIRECT
        return (label, "—", "", result.error, True)

    if is_claimed(state, name, today) or default == "estimate":
        return (SOURCE_ESTIMATE, "—", "", "", False)
    return (SOURCE_DIRECT, "—", "", "", False)


# --------------------------------------------------------------------------
# 本地服务用的视图模型 / 配置读写 / 同步（与 CLI 共用适配器，绝不含密钥）
# --------------------------------------------------------------------------

def build_channel_views(channels, state, today=None):
    """页面与 /api/state 共用的视图：只含展示字段，不含任何令牌。"""
    views = []
    sync = state.get("sync") if isinstance(state.get("sync"), dict) else {}
    for channel in channels:
        name = channel["name"]
        label, rem_text, synced_at, error, failed = describe_source(channel, state, today)
        raw = sync.get(name)
        result = BalanceResult.from_dict(raw) if raw else None
        level, _ = grade_risk(channel.get("overage_policy", "未知"))
        views.append({
            "name": name,
            "claimed": is_claimed(state, name, today),
            "risk": level,
            "source": label,
            "remaining": rem_text,
            "synced_at": synced_at,
            "error": error,
            "failed": failed,
            "unconfigured": bool(result and not result.ok and _is_unconfigured(result)),
            "has_adapter": bool(channel.get("adapter")),
            "links": [{"label": lab, "url": url} for lab, url in _links(channel)],
        })
    return views


def build_view(channels, state, today=None):
    views = build_channel_views(channels, state, today)
    claimed = sum(1 for v in views if v["claimed"])
    return {
        "date": today_str(today),
        "claimed": claimed,
        "total": len(views),
        "pct": round(claimed * 100 / len(views)) if views else 0,
        "channels": views,
    }


def _target_keys():
    return {t["key"] for t in WEB_CONFIG_TARGETS}


def config_view(local):
    """配置页/接口的视图：密钥只显示尾号，输入框永远不预填。"""
    saved = local.get("channels")
    if not isinstance(saved, dict):
        saved = {}
    targets = []
    for t in WEB_CONFIG_TARGETS:
        bucket = saved.get(t["key"])
        if not isinstance(bucket, dict):
            bucket = {}
        fields = []
        for key, label, secret, help_text in t["fields"]:
            value = bucket.get(key)
            text = "" if value is None else str(value).strip()
            ok = bool(text) and not text.startswith("REPLACE_ME")
            if secret:
                status = ("已配置（尾号 %s）" % text[-4:]) if ok and len(text) >= 4 else (
                    "已配置（已隐藏）" if ok else "未配置")
            else:
                status = ("当前：%s" % text) if ok else "未配置"
            fields.append({
                "key": key, "label": label, "secret": bool(secret),
                "help": help_text, "status": status, "configured": ok,
            })
        targets.append({
            "key": t["key"], "name": t["name"], "adapter": t["adapter"],
            "adapter_label": t["adapter_label"], "builtin": t["builtin"],
            "purpose": t.get("purpose", ""), "no_bind": t.get("no_bind", ""),
            "fields": fields, "configured": all(f["configured"] for f in fields),
        })
    return {"targets": targets, "push": push_view(local)}


def save_local_config(data, path=DEFAULT_LOCAL_CONFIG):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def save_web_config(local_path, updates):
    """把页面提交的非空字段合并进 config.local.json；空值/占位符＝不修改。

    只接受 WEB_CONFIG_TARGETS 预定义的字段，避免页面写入任意键；密钥只落本地文件。
    """
    local = load_local_config(local_path)
    channels_local = local.get("channels")
    if not isinstance(channels_local, dict):
        channels_local = {}
    extras = local.get("_web_extra_channels")
    if not isinstance(extras, list):
        extras = []
    known_extra = {c.get("name") for c in extras if isinstance(c, dict)}
    targets = {t["key"]: t for t in WEB_CONFIG_TARGETS}
    for key, fields in (updates or {}).items():
        if key not in targets or not isinstance(fields, dict):
            continue
        allowed = {f[0] for f in targets[key]["fields"]}
        bucket = channels_local.get(key)
        if not isinstance(bucket, dict):
            bucket = {}
        for field, value in fields.items():
            if field not in allowed:
                continue
            text = "" if value is None else str(value).strip()
            if not text or text.startswith("REPLACE_ME"):
                continue  # 留空表示不修改
            bucket[field] = text
        channels_local[key] = bucket
        if not targets[key]["builtin"] and key not in known_extra:
            extras.append({"name": key, "adapter": targets[key]["adapter"], "source": "api"})
            known_extra.add(key)
    local["channels"] = channels_local
    local["_web_extra_channels"] = extras
    save_local_config(local, local_path)
    return local


def clear_web_config(local_path, key=None, clear_all=False):
    """清除单个或全部渠道配置；不触碰其他本地字段。"""
    local = load_local_config(local_path)
    channels_local = local.get("channels")
    if not isinstance(channels_local, dict):
        channels_local = {}
    extras = local.get("_web_extra_channels")
    if not isinstance(extras, list):
        extras = []
    if clear_all:
        # 只清密钥槽位；自加渠道属于「渠道清单」，不随清密钥一起删掉
        for known in _target_keys():
            channels_local.pop(known, None)
        extras = [c for c in extras
                  if isinstance(c, dict) and c.get("name") not in _target_keys()]
    elif key in _target_keys():
        channels_local.pop(key, None)
        extras = [c for c in extras
                  if not (isinstance(c, dict) and c.get("name") == key)]
    local["channels"] = channels_local
    local["_web_extra_channels"] = extras
    save_local_config(local, local_path)
    return local


def valid_channel_url(value):
    """自加渠道的链接校验：留空合法；否则只认 http/https，挡 javascript: 等伪协议。"""
    text = "" if value is None else str(value).strip()
    return text == "" or text.startswith(("http://", "https://"))


def _deleted_presets(local):
    value = local.get("_deleted_presets")
    return set(v for v in value if isinstance(v, str)) if isinstance(value, list) else set()


def _custom_channels(local):
    extras = local.get("_web_extra_channels")
    return [c for c in extras if isinstance(c, dict)] if isinstance(extras, list) else []


def web_channels(base_channels, local):
    """巡检列表 = 默认预设（减去被删的） + 用户自加渠道（均存本机，不进仓库）。

    自加渠道不需要适配器：没有官方余额接口的渠道照样能提醒 + 直达。
    按名称去重，预设优先；同名自加渠道视为被预设覆盖，避免列表出现两条。
    """
    deleted = _deleted_presets(local)
    result = [c for c in base_channels
              if isinstance(c, dict) and c.get("name") and c.get("name") not in deleted]
    seen = {c["name"] for c in result}
    for c in _custom_channels(local):
        name = c.get("name")
        if not name or name in seen:
            continue
        result.append(c)
        seen.add(name)
    return result


def mark_onboarding_done(state_path=DEFAULT_STATE):
    """新手引导看完/跳过后写本地状态，之后不再弹（手机端不显示、也不写）。"""
    state = load_state(state_path)
    state["onboarding_done"] = True
    save_state(state, state_path)
    return state


def add_channel(base_channels, local_path, data):
    """新增自加渠道。返回 (local, error)；error 非空表示校验失败，不写入。"""
    data = data or {}
    name = str(data.get("name") or "").strip()
    if not name:
        return None, "渠道名称不能为空"
    claim = str(data.get("claim_url") or "").strip()
    console = str(data.get("console_url") or "").strip()
    if not valid_channel_url(claim) or not valid_channel_url(console):
        return None, "链接只支持 http:// 或 https:// 开头（留空表示没有链接）"
    local = load_local_config(local_path)
    extras = _custom_channels(local)
    if any(c.get("name") == name for c in extras):
        return None, "已存在同名渠道"
    deleted = _deleted_presets(local)
    base_names = {c.get("name") for c in base_channels if isinstance(c, dict)}
    if name in base_names:
        deleted.add(name)  # 与预设同名：自加渠道覆盖预设
    channel = {
        "name": name,
        "source": "direct",
        "quota": str(data.get("quota") or "").strip(),
        "reset_rule": str(data.get("reset_rule") or "").strip(),
        "expiry": str(data.get("expiry") or "").strip(),
        "overage_policy": "未知",
        "claim_url": claim,
        "console_url": console,
        "notes": str(data.get("notes") or "").strip(),
    }
    extras.append(channel)
    local["_web_extra_channels"] = extras
    local["_deleted_presets"] = sorted(deleted)
    save_local_config(local, local_path)
    return local, None


def delete_channel(base_channels, local_path, name):
    """删除渠道：自加渠道从本地移除；预设渠道记入隐藏列表（可恢复）。"""
    name = str(name or "").strip()
    if not name:
        return None, "未指定渠道"
    local = load_local_config(local_path)
    extras = _custom_channels(local)
    base_names = {c.get("name") for c in base_channels if isinstance(c, dict)}
    if any(c.get("name") == name for c in extras):
        local["_web_extra_channels"] = [c for c in extras if c.get("name") != name]
        if name in base_names:
            deleted = _deleted_presets(local)
            deleted.discard(name)  # 删掉覆盖层后，预设恢复显示
            local["_deleted_presets"] = sorted(deleted)
        save_local_config(local, local_path)
        return local, None
    if name in base_names:
        deleted = _deleted_presets(local)
        deleted.add(name)
        local["_deleted_presets"] = sorted(deleted)
        save_local_config(local, local_path)
        return local, None
    return None, "未找到该渠道"


def restore_default_channels(local_path):
    """恢复默认预设：把被删除的预设找回来，不动用户自己加的渠道。"""
    local = load_local_config(local_path)
    local.pop("_deleted_presets", None)
    save_local_config(local, local_path)
    return local


def _secret_values(local):
    secret_keys = {f[0] for t in WEB_CONFIG_TARGETS for f in t["fields"] if f[2]}
    saved = local.get("channels")
    values = set()
    if isinstance(saved, dict):
        for bucket in saved.values():
            if not isinstance(bucket, dict):
                continue
            for key, value in bucket.items():
                if key in secret_keys and value is not None:
                    text = str(value).strip()
                    if len(text) >= 4:
                        values.add(text)
    return values


def _scrub(text, secret_values):
    """防御性脱敏：错误文案里若意外带出令牌，先抹掉再写状态/返回页面。"""
    text = str(text)
    for value in sorted(secret_values, key=len, reverse=True):
        text = text.replace(value, "****")
    return text


def web_sync(channels, local, today=None):
    """页面「同步余额」：复用 fetch_balance 适配器，返回统计与状态（无密钥）。"""
    secrets_by_name = local.get("channels")
    if not isinstance(secrets_by_name, dict):
        secrets_by_name = {}
    values = _secret_values(local)
    sync_state = {}
    ok = failed = missing = 0
    for channel in channels:
        name = channel["name"]
        if not channel.get("adapter"):
            continue
        cfg = dict(channel)
        cfg.update(secrets_by_name.get(name) or {})
        result = fetch_balance(cfg)
        item = result.to_dict()
        if item.get("error"):
            item["error"] = _scrub(item["error"], values)
        if item.get("detail"):
            item["detail"] = _scrub(item["detail"], values)
        sync_state[name] = item
        if result.ok:
            ok += 1
        elif _is_unconfigured(result):
            missing += 1
        else:
            failed += 1
    return {"ok": ok, "failed": failed, "missing": missing}, sync_state


def _unmark(state, channel_name, today=None):
    """取消今日已领（与 mark_claimed 对称，页面点第二次时用）。"""
    key = today_str(today)
    claimed = state.setdefault("claimed", {})
    dates = [d for d in _claimed_dates(claimed.get(channel_name)) if d != key]
    if dates:
        claimed[channel_name] = dates
    else:
        claimed.pop(channel_name, None)
    return state


# --------------------------------------------------------------------------
# Server 酱微信推送（SendKey 只存 config.local.json；内容脱敏）
# --------------------------------------------------------------------------

def valid_hhmm(value):
    """校验 HH:MM（24 小时制）；空串视为合法（表示关闭/未设置）。"""
    text = "" if value is None else str(value).strip()
    return text == "" or bool(HHMM_RE.match(text))


def push_view(local):
    """配置页推送区视图：SendKey 只给「已配置/尾号」，绝不回显完整值。"""
    push = local.get("push") if isinstance(local.get("push"), dict) else {}
    key = str(push.get("sendkey") or "").strip()
    configured = bool(key) and not key.startswith("REPLACE_ME")
    tail = key[-4:] if configured and len(key) >= 4 else ""
    return {
        "sendkey_configured": configured,
        "sendkey_tail": tail,
        "enabled": bool(push.get("enabled")),
        "time": str(push.get("time") or ""),
    }


def save_push_config(local_path, updates):
    """保存 SendKey / 定时开关 / 时间；留空不修改，clear_sendkey 显式清除。"""
    local = load_local_config(local_path)
    push = local.get("push") if isinstance(local.get("push"), dict) else {}
    updates = updates or {}
    if "sendkey" in updates:
        value = str(updates["sendkey"] or "").strip()
        if value and not value.startswith("REPLACE_ME"):
            push["sendkey"] = value
    if bool(updates.get("clear_sendkey")):
        push.pop("sendkey", None)
    if "enabled" in updates:
        push["enabled"] = bool(updates["enabled"])
    if "time" in updates:
        value = str(updates["time"] or "").strip()
        if valid_hhmm(value):
            push["time"] = value
    local["push"] = push
    save_local_config(local, local_path)
    return local


def build_push_content(channels, state, today=None):
    """生成推送文案 (title, desp)。

    绝不含：密钥 / SendKey / 余额明细数字。只含日期、已领/未领计数、
    每渠道已领/未领状态与直达链接（链接只认 http/https）。
    """
    day = today_str(today)
    own = date.fromisoformat(day)
    view = build_view(channels, state, own)
    title = ("免费AI额度巡检 %s" % day)[:32]
    lines = [
        "# 免费 AI 额度巡检",
        "",
        "日期：%s" % day,
        "今日已领：%d/%d" % (view["claimed"], view["total"]),
        "",
    ]
    for v in view["channels"]:
        status = "已领" if v["claimed"] else "未领"
        line = "- %s：%s" % (v["name"], status)
        links = [l for l in v["links"] if l["url"].startswith(("http://", "https://"))]
        if links:
            line += "  " + " / ".join("[%s](%s)" % (l["label"], l["url"]) for l in links)
        lines.append(line)
    lines += ["", "领取动作请本人在官方页面完成。"]
    return title, "\n".join(lines)


def _push_error_message(exc, sendkey):
    """推送失败文案：脱敏（绝不回显 SendKey），不暴露请求细节。"""
    text = "推送失败：%s" % exc
    return _scrub(text, {sendkey} if sendkey else set())


def send_serverchan(sendkey, title, desp, opener=None):
    """POST 到 Server 酱；不跟随重定向、带超时、错误如实降级且不回显 SendKey。

    返回 (ok, message)。opener 可注入以便测试（默认用带 _NoRedirectHandler 的 _open）。
    """
    key = str(sendkey or "").strip()
    if not key:
        return False, "未配置 SendKey，请先在配置页填写"
    url = "%s/%s.send" % (PUSH_API_BASE, urllib.parse.quote(key, safe=""))
    payload = urllib.parse.urlencode({
        "title": str(title)[:32],
        "desp": desp,
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=payload, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        resp = (opener or _open)(req, timeout=HTTP_TIMEOUT)
        try:
            raw = resp.read()
        finally:
            close = getattr(resp, "close", None)
            if close:
                close()
        data = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return False, _push_error_message("HTTP %s" % exc.code, key)
    except Exception as exc:
        return False, _push_error_message(exc, key)
    if isinstance(data, dict) and data.get("code") == 0:
        return True, "推送成功"
    reason = data.get("message") if isinstance(data, dict) else "响应格式异常"
    return False, _push_error_message(reason or "接口返回失败", key)


def should_push_now(push_cfg, now_dt, last_push_date):
    """可测的定时判定：开启 + 时间到点 + 当天未推过 → True。"""
    if not isinstance(push_cfg, dict) or not push_cfg.get("enabled"):
        return False
    when = str(push_cfg.get("time") or "").strip()
    if not HHMM_RE.match(when):
        return False
    if now_dt.strftime("%H:%M") != when:
        return False
    return last_push_date != now_dt.date().isoformat()


def push_tick(ctx, runtime, now_dt=None):
    """服务定时钩子：到点推一次，当天只推一次（发过即记日期，含失败尝试）。

    返回 None 表示未到点；否则返回 (ok, message)。
    """
    now_dt = now_dt or datetime.now()
    local = load_local_config(ctx.local_path)
    push_cfg = local.get("push") if isinstance(local.get("push"), dict) else {}
    if not should_push_now(push_cfg, now_dt, runtime.last_push_date):
        return None
    runtime.last_push_date = now_dt.date().isoformat()  # 当天只推一次，失败也记为已尝试
    sendkey = str(push_cfg.get("sendkey") or "").strip()
    if not sendkey:
        return False, "未配置 SendKey，请先在配置页填写"
    title, desp = build_push_content(ctx.channels(), ctx.state(), now_dt.date())
    return send_serverchan(sendkey, title, desp)


# --------------------------------------------------------------------------
# 报告渲染
# --------------------------------------------------------------------------

def _links(channel):
    result = []
    for label, key in (("签到直达", "claim_url"), ("控制台", "console_url")):
        url = (channel.get(key) or "").strip()
        # 直达链接只认 http/https，挡 javascript: 等伪协议进报告页
        if url.startswith(("http://", "https://")):
            result.append((label, url))
    return result


def _buttons_html(channel):
    e = html.escape
    buttons = []
    for label, url in _links(channel):
        cls = "btn" if label == "签到直达" else "btn btn-secondary"
        buttons.append('<a class="%s" href="%s" target="_blank" rel="noopener">%s</a>'
                       % (cls, e(url), e(label)))
    return "".join(buttons) if buttons else '<span class="muted">暂无官方直达链接</span>'


def _status_badge(claimed):
    if claimed:
        return '<span class="badge badge-claimed">已领</span>'
    return '<span class="badge badge-unclaimed">未领</span>'


def _risk_badge(level):
    cls = {"低": "low", "中": "medium", "高": "high", "未知": "unknown"}.get(
        level, "unknown")
    return '<span class="badge risk-%s">%s</span>' % (cls, html.escape(level))


def _source_badge(label, failed):
    cls = {
        SOURCE_API: "source-api",
        SOURCE_ESTIMATE: "source-estimate",
        SOURCE_DIRECT: "source-direct",
    }.get(label, "source-direct")
    if failed:
        cls = "source-failed"
    return '<span class="badge %s">%s</span>' % (cls, html.escape(label))


def render_markdown(channels, state, today=None):
    day = today_str(today)
    e = lambda s: str(s)
    claimed_count = sum(1 for c in channels if is_claimed(state, c["name"], today))
    api_count = sum(1 for c in channels if describe_source(c, state, today)[0] == SOURCE_API)
    lines = [
        "# 免费 AI 额度巡检报告",
        "",
        "- 巡检日期：%s" % day,
        "- 版本：v%s" % VERSION,
        "- 数据来源：%d 个渠道接口实测同步；其余为规则推算或仅直达" % api_count,
        "- 红线：不存账号密码 / 不模拟登录 / 不读浏览器登录态 / 不自动签到",
        "- 今日已领：%d/%d" % (claimed_count, len(channels)),
        "",
        "## 今日概览",
        "",
        "| 渠道 | 数据来源 | 剩余额度 | 今日领取 | 扣费风险 | 一键直达 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for c in channels:
        label, rem_text, synced_at, error, failed = describe_source(c, state, today)
        status = "已领" if is_claimed(state, c["name"], today) else "未领"
        level, _ = grade_risk(c.get("overage_policy", "未知"))
        links = " / ".join("[%s](%s)" % (label_, url) for label_, url in _links(c)) or "—"
        lines.append("| %s | %s | %s | %s | %s | %s |" % (
            c["name"], label + ("（同步失败）" if failed else ""), rem_text, status, level, links))
    lines += ["", "## 渠道明细", ""]
    for c in channels:
        label, rem_text, synced_at, error, failed = describe_source(c, state, today)
        status = "已领" if is_claimed(state, c["name"], today) else "未领"
        level, desc = grade_risk(c.get("overage_policy", "未知"))
        links = _links(c)
        link_text = " / ".join("[%s](%s)" % (label_, url) for label_, url in links) if links else "—"
        lines += [
            "### %s" % c["name"],
            "",
            "- 额度说明：%s" % c.get("quota", ""),
            "- 数据来源：**%s**" % label,
        ]
        if label == SOURCE_API:
            lines += [
                "- 剩余额度：%s" % rem_text,
                "- 同步时间：%s" % synced_at,
            ]
        else:
            lines += ["- 剩余额度：未实测（不编数字）"]
        if failed:
            lines += ["- ⚠ 同步失败：%s（已降级显示，未假装同步成功）" % error]
        lines += [
            "- 今日领取状态：**%s**" % status,
            "- 重置规则：%s" % c.get("reset_rule", ""),
            "- 到期说明：%s" % c.get("expiry", ""),
            "- 扣费风险：%s（%s）" % (level, desc),
            "- 一键直达：%s" % link_text,
            "- 备注：额度规则以官方页面为准",
            "",
        ]
    return "\n".join(lines)


def render_html(channels, state, today=None):
    """移动端优先的产品级 HTML 报告：深浅双主题 + 卡片 + 数据来源标注。"""
    day = today_str(today)
    e = html.escape
    total = len(channels)
    claimed_count = sum(1 for c in channels if is_claimed(state, c["name"], today))
    pct = round(claimed_count * 100 / total) if total else 0
    parts = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        "<title>免费 AI 额度巡检报告</title>",
        "<style>",
        HTML_CSS,
        "</style>",
        "</head>",
        "<body>",
        '<div class="wrap">',
        '<header class="hero">',
        '<div class="hero-top"><h1>免费 AI 额度巡检</h1>'
        '<span class="kicker">Daily Watch</span></div>',
        '<p class="hero-date">巡检日期 · %s</p>' % e(day),
        '<div class="progress">',
        '<div class="progress-head"><span>今日已领</span><strong>%d / %d</strong></div>' % (
            claimed_count, total),
        '<div class="progress-track">'
        '<span class="progress-fill" style="width:%d%%"></span></div>' % pct,
        "</div>",
        "</header>",
        '<div class="notice">',
        '<p>数据来源分三级：<strong>接口实测同步</strong>（附同步时间与真实剩余）、'
        '<strong>规则推算</strong>（手动标记）、<strong>仅直达</strong>。'
        '未配置密钥时仍能生成报告。</p>',
        '<p>红线：不存账号密码 / 不模拟登录 / 不读浏览器登录态 / 不自动签到</p>',
        "</div>",
        '<h2 class="section-title">今日概览</h2>',
        '<p class="hint">点下方大按钮即可直达官方页面领取（领取动作由你本人在官方页面完成）</p>',
        '<div class="grid">',
    ]
    for c in channels:
        level, _ = grade_risk(c.get("overage_policy", "未知"))
        label, rem_text, synced_at, error, failed = describe_source(c, state, today)
        tags = "%s%s%s" % (
            _status_badge(is_claimed(state, c["name"], today)),
            _risk_badge(level),
            _source_badge(label, failed),
        )
        parts += [
            '<section class="card">',
            '<div class="card-head"><h3>%s</h3></div>' % e(c["name"]),
            '<div class="card-tags">%s</div>' % tags,
            '<div class="balance-line">剩余额度：<span class="num">%s</span></div>' % e(rem_text),
            '<div class="btn-row">%s</div>' % _buttons_html(c),
            "</section>",
        ]
    parts += [
        "</div>",
        '<div class="legend">',
        '<span><i class="ok"></i>已领</span><span><i class="claim"></i>未领</span>',
        '<span><i class="low"></i>低</span><span><i class="mid"></i>中</span>',
        '<span><i class="high"></i>高</span><span><i class="unk"></i>未知</span>',
        "</div>",
        '<h2 class="section-title">渠道明细</h2>',
        '<div class="grid">',
    ]
    for c in channels:
        level, desc = grade_risk(c.get("overage_policy", "未知"))
        label, rem_text, synced_at, error, failed = describe_source(c, state, today)
        detail_rows = [
            '<div><dt>额度说明</dt><dd>%s</dd></div>' % e(c.get("quota", "")),
            '<div><dt>数据来源</dt><dd>%s</dd></div>' % _source_badge(label, failed),
        ]
        if label == SOURCE_API:
            detail_rows.append('<div><dt>剩余额度</dt><dd>%s</dd></div>' % e(rem_text))
            detail_rows.append('<div><dt>同步时间</dt><dd>%s</dd></div>' % e(synced_at))
        else:
            detail_rows.append('<div><dt>剩余额度</dt><dd>未实测（不编数字）</dd></div>')
        detail_rows += [
            '<div><dt>今日领取</dt><dd>%s</dd></div>' % _status_badge(
                is_claimed(state, c["name"], today)),
            '<div><dt>重置规则</dt><dd>%s</dd></div>' % e(c.get("reset_rule", "")),
            '<div><dt>到期说明</dt><dd>%s</dd></div>' % e(c.get("expiry", "")),
            '<div><dt>扣费风险</dt><dd>%s %s</dd></div>' % (_risk_badge(level), e(desc)),
            '<div><dt>备注</dt><dd>额度规则以官方页面为准</dd></div>',
        ]
        parts += [
            '<section class="card">',
            '<div class="card-head"><h3>%s</h3></div>' % e(c["name"]),
            '<dl class="detail-list">%s</dl>' % "".join(detail_rows),
            ('<p class="sync-error">⚠ 同步失败：%s（已降级显示，未假装同步成功）</p>' % e(error))
            if failed else "",
            '<div class="btn-row">%s</div>' % _buttons_html(c),
            "</section>",
        ]
    parts += [
        "</div>",
        '<p class="foot">免费 AI 额度巡检台 v%s · 领取动作由本人在官方页面完成</p>' % VERSION,
        "</div>", "</body>", "</html>",
    ]
    return "\n".join(parts)


def write_report(channels, state, today, out_md, out_html):
    md = render_markdown(channels, state, today)
    ht = render_html(channels, state, today)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(md)
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(ht)
    return md, ht


# --------------------------------------------------------------------------
# 本地巡检台页面（浏览器版，延续报告卡片风格）
# --------------------------------------------------------------------------

def _page_head(title):
    return [
        "<!DOCTYPE html>", '<html lang="zh-CN">', "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        "<title>%s</title>" % html.escape(title),
        "<style>", HTML_CSS, "\n", APP_CSS, "</style>",
        "</head>", "<body>", '<div class="wrap">',
    ]


_APP_JS_COMMON = (
    "const msgBox=document.getElementById('msg');"
    "function showMsg(t,bad){msgBox.textContent=t;msgBox.className='msg '+(bad?'bad':'good');msgBox.hidden=false;}"
    "async function post(url,data){"
    "const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},"
    "body:JSON.stringify(data||{})});let j={};try{j=await r.json();}catch(e){}"
    "if(!r.ok||!j.ok)throw new Error(j.error||('请求失败 '+r.status));return j;}"
)


def render_login_html(need_init, error=""):
    """NAS 管理员登录/初始化页：未登录只看到这一页，不含任何口令或初始化码。"""
    e = html.escape
    if need_init:
        form = (
            '<h2 class="section-title">首次使用：设置管理员口令</h2>'
            '<div class="notice"><p>这是你自己的 NAS 巡检台，仅家里局域网可访问。'
            '请在 NAS 的 Docker 日志里找到本次的<strong>一次性初始化码</strong>，填到下面，'
            '再设一个管理员口令。初始化码用完即失效，重启还没设置会重新生成。</p>'
            '<p>口令只以加盐哈希保存在数据卷，不会明文存储、不会显示在页面上；'
            '请设一个不易猜的口令（至少 6 位），别用 123456 这种弱口令。</p></div>'
            '<form id="loginform">'
            '<div class="field"><label for="f-code">一次性初始化码</label>'
            '<p class="field-help">在 NAS 的容器日志里，形如「初始化码：XXXXXXXXXXXX」。</p>'
            '<input id="f-code" type="text" autocomplete="off" autocapitalize="characters"></div>'
            '<div class="field"><label for="f-pw">设置管理员口令</label>'
            '<input id="f-pw" type="password" autocomplete="new-password"></div>'
            '<div class="btn-row"><button type="submit" class="tool-btn primary">进入巡检台</button></div>'
            '</form>'
        )
        endpoint = "/api/nas/init"
        js = (
            "document.getElementById('loginform').onsubmit=async function(ev){ev.preventDefault();"
            "const d={code:document.getElementById('f-code').value.trim(),"
            "password:document.getElementById('f-pw').value};"
            "try{await post('" + endpoint + "',d);location.href='/';}"
            "catch(e){showMsg(e.message,true);}};"
        )
    else:
        form = (
            '<h2 class="section-title">管理员登录</h2>'
            '<div class="notice"><p>巡检台只允许家里局域网访问。请输入管理员口令继续；'
            '连续输错会临时锁定，防止局域网内有人乱猜。</p></div>'
            '<form id="loginform">'
            '<div class="field"><label for="f-pw">管理员口令</label>'
            '<input id="f-pw" type="password" autocomplete="current-password"></div>'
            '<div class="btn-row"><button type="submit" class="tool-btn primary">登录</button></div>'
            '</form>'
        )
        endpoint = "/api/nas/login"
        js = (
            "document.getElementById('loginform').onsubmit=async function(ev){ev.preventDefault();"
            "const d={password:document.getElementById('f-pw').value};"
            "try{await post('" + endpoint + "',d);location.href='/';}"
            "catch(e){showMsg(e.message,true);}};"
        )
    err_html = ('<div class="msg bad">%s</div>' % e(error)) if error else ""
    parts = _page_head("管理员登录 · 免费 AI 额度巡检台") + [
        form, err_html,
        '<div class="msg" id="msg" hidden></div>',
        '<p class="foot">免费 AI 额度巡检台 v%s · 仅局域网访问，领取由本人在官方页面完成</p>' % VERSION,
        "<script>", _APP_JS_COMMON, js, "</script>",
        "</div>", "</body>", "</html>",
    ]
    return "\n".join(parts)


def render_app_html(channels, state, today=None, is_local=True, nas=False):
    """巡检台首页：同步/刷新/配置/手机访问/推送按钮 + 每渠道「标记已领」开关。

    is_local=False（手机端）时不显示配置与推送入口，只保留同步、标记与直达。
    """
    view = build_view(channels, state, today)
    e = html.escape
    # 新手引导：只在本机首次显示，可跳过；看完/跳过后写本地状态，不再打扰。手机端不弹。
    onboarding = (
        '<section class="card onboarding" id="onboarding">'
        '<div class="card-head"><h3>三步上手（可跳过）</h3></div>'
        '<p class="onb-progress" id="onb-progress">第 1 / 3 步</p>'
        '<div class="onb-step" data-onb="0">'
        '<p><strong>第 1 步：先看看，不绑也能用</strong></p>'
        '<p>提醒、签到直达现在就能用。今天领过了就点卡片下的「标记已领」记一下，明天自动回到「未领」。</p>'
        '</div>'
        '<div class="onb-step" data-onb="1" hidden>'
        '<p><strong>第 2 步：绑 key，看真实余额（可选）</strong></p>'
        '<p>想看真实剩余额度，点上方「配置密钥」；每把钥匙都写了去哪拿、绑了有什么用、不绑会怎样。'
        '不绑也完全不影响提醒和直达。</p>'
        '</div>'
        '<div class="onb-step" data-onb="2" hidden>'
        '<p><strong>第 3 步：绑微信推送，人在外面也能收到（可选）</strong></p>'
        '<p>在配置页填 Server 酱 SendKey，每天到点把摘要推到微信。人在外面打不开家里 WiFi 的巡检台，'
        '就靠这条推送。不绑也能正常用电脑和手机。</p>'
        '</div>'
        '<div class="btn-row">'
        '<button type="button" class="tool-btn" id="onb-skip">跳过引导</button>'
        '<button type="button" class="tool-btn primary" id="onb-next">下一步</button>'
        '</div></section>'
    ) if (is_local and not nas and not state.get("onboarding_done")) else ""
    onboarding_js = (
        "var onb=document.getElementById('onboarding');if(onb){"
        "var onbSteps=onb.querySelectorAll('[data-onb]'),onbIdx=0;"
        "function onbShow(){onbSteps.forEach(function(s){s.hidden=(+s.getAttribute('data-onb')!==onbIdx);});"
        "document.getElementById('onb-progress').textContent='第 '+(onbIdx+1)+' / '+onbSteps.length+' 步';"
        "document.getElementById('onb-next').textContent=(onbIdx===onbSteps.length-1)?'我知道了':'下一步';}"
        "function onbFinish(){post('/api/onboarding/done',{}).catch(function(){});onb.hidden=true;}"
        "document.getElementById('onb-next').onclick=function(){"
        "if(onbIdx>=onbSteps.length-1){onbFinish();}else{onbIdx++;onbShow();}};"
        "document.getElementById('onb-skip').onclick=onbFinish;onbShow();}"
    ) if (is_local and not nas and not state.get("onboarding_done")) else ""
    # 手机端（局域网 IP 访问）不展示任何配置 / 密钥 / 推送入口
    if nas:
        local_tools = (
            '<a class="tool-btn" href="/config">配置密钥</a>'
            '<button type="button" class="tool-btn" id="btn-push">推送到微信</button>'
            '<button type="button" class="tool-btn" id="btn-nas-qr">手机扫码</button>'
            '<button type="button" class="tool-btn" id="btn-nas-logout">退出登录</button>'
        )
    else:
        local_tools = (
            '<a class="tool-btn" href="/config">配置密钥</a>'
            '<button type="button" class="tool-btn" id="btn-push">推送到微信</button>'
            '<button type="button" class="tool-btn" id="btn-lan" data-on="0">手机访问</button>'
            '<button type="button" class="tool-btn" id="btn-exit">退出巡检台</button>'
        ) if is_local else ""
    # 退出按钮只在桌面本机模式出现：手机端（局域网访问）与 NAS 常开模式都不渲染。
    exit_js = (
        "document.getElementById('btn-exit').onclick=function(){"
        "if(!window.confirm('确定退出巡检台吗？退出后服务会停止，需重新双击启动。'))return;"
        "post('/api/exit',{}).then(function(){"
        "document.body.innerHTML='<div style=\"text-align:center;padding:4rem 1rem\">"
        "<h1>已退出巡检台</h1><p>服务已停止，可以关闭这个标签页了。</p></div>';"
        "}).catch(function(e){showMsg(e.message,true);});};"
    ) if (is_local and not nas) else ""
    parts = _page_head("免费 AI 额度巡检台") + [
        '<header class="hero">',
        '<div class="hero-top"><h1>免费 AI 额度巡检</h1>'
        '<span class="kicker">Daily Watch</span></div>',
        '<p class="hero-date">巡检日期 · %s</p>' % e(view["date"]),
        '<div class="progress">',
        '<div class="progress-head"><span>今日已领</span><strong>%d / %d</strong></div>' % (
            view["claimed"], view["total"]),
        '<div class="progress-track">'
        '<span class="progress-fill" style="width:%d%%"></span></div>' % view["pct"],
        "</div>", "</header>",
        '<div class="toolbar">',
        '<button type="button" class="tool-btn primary" id="btn-sync">同步余额</button>',
        '<button type="button" class="tool-btn" id="btn-refresh">刷新</button>',
        local_tools,
        "</div>",
        '<div class="msg" id="msg" hidden></div>',
        onboarding,
        ('<section class="card" id="lan-panel" hidden>'
         '<div class="card-head"><h3>手机访问（同一 WiFi）</h3></div>'
         '<p class="field-help" id="lan-tip"></p>'
         '<p class="field-help" id="lan-ip-select-wrap" hidden>'
         '<label for="lan-ip-select">电脑有多个网卡，请选择手机接入的同一个网络：</label>'
         '<select id="lan-ip-select" style="max-width:100%"></select></p>'
         '<div id="lan-qr" style="display:flex;justify-content:center;margin:.5rem 0"></div>'
         '<p class="muted" id="lan-link"></p>'
         '<p class="field-status" id="lan-code"></p>'
         '<p class="field-help">用手机相机扫上面的二维码打开巡检台；首次需输入或链接自带验证码，'
         '之后手机会自动记住。只在家里同一 WiFi 有效，人在外面打不开，靠微信推送看摘要。'
         '关闭开关或停止服务后验证码立即失效。</p>'
         '</section>') if (is_local and not nas) else "",
        ('<section class="card" id="nas-panel" hidden>'
         '<div class="card-head"><h3>手机扫码访问（同一 WiFi）</h3></div>'
         '<div id="nas-qr" style="display:flex;justify-content:center;margin:.5rem 0"></div>'
         '<p class="muted" id="nas-link"></p>'
         '<p class="field-help">二维码只是 NAS 的局域网地址，不含任何口令或密钥。'
         '手机扫码打开后同样要输入管理员口令；登录后标记、同步、直达都能用。'
         '人在外面打不开家里局域网，靠微信推送看摘要。</p>'
         '</section>') if nas else "",
        '<div class="notice">',
        '<p>点卡片上的「标记已领」记录今天；点「同步余额」拉取真实余额后页面会自动更新。'
        '领取动作由你本人在官方页面完成。</p>',
        '<p>红线：不存账号密码 / 不模拟登录 / 不读浏览器登录态 / 不自动签到。</p>',
        "</div>",
        '<h2 class="section-title">今日概览</h2>',
        ('<p class="hint">点大按钮直达官方页面领取；「配置密钥」里有每个字段的中文说明。</p>'
         if is_local else
         '<p class="hint">点大按钮直达官方页面领取；领取动作由你本人在官方页面完成。</p>'),
        '<div class="grid">',
    ]
    for channel, v in zip(channels, view["channels"]):
        tags = "%s%s%s" % (
            _status_badge(v["claimed"]),
            _risk_badge(v["risk"]),
            _source_badge(v["source"], v["failed"]),
        )
        if v["unconfigured"]:
            tags += '<span class="badge badge-unconfigured">未配置密钥</span>'
        cls = "action-btn done" if v["claimed"] else "action-btn"
        text = "已领 ✓（点此取消）" if v["claimed"] else "标记已领"
        mark_btn = (
            '<button type="button" class="%s" data-mark="%s" data-name="%s">%s</button>'
            % (cls, "1" if v["claimed"] else "0", e(v["name"], quote=True), e(text))
        )
        parts += [
            '<section class="card">',
            '<div class="card-head"><h3>%s</h3></div>' % e(v["name"]),
            '<div class="card-tags">%s</div>' % tags,
            '<div class="balance-line">剩余额度：<span class="num">%s</span></div>' % e(v["remaining"]),
            ('<p class="muted">%s</p>' % e(channel["notes"])) if channel.get("notes") else "",
            '<div class="btn-row">%s</div>' % _buttons_html(channel),
            '<div class="card-actions">%s</div>' % mark_btn,
            "</section>",
        ]
    parts += [
        "</div>",
        '<div class="legend">',
        '<span><i class="ok"></i>已领</span><span><i class="claim"></i>未领</span>',
        '<span><i class="low"></i>低</span><span><i class="mid"></i>中</span>',
        '<span><i class="high"></i>高</span><span><i class="unk"></i>未知</span>',
        "</div>",
        ('<p class="foot">免费 AI 额度巡检台 v%s · 跑在 NAS 上，仅局域网访问，领取由本人在官方页面完成</p>'
         if nas else
         '<p class="foot">免费 AI 额度巡检台 v%s · 服务只在本机运行，领取由本人在官方页面完成</p>'
         ) % VERSION,
        "<script>",
        _APP_JS_COMMON,
        "document.getElementById('btn-sync').onclick=async function(){"
        "try{const j=await post('/api/sync',{});"
        "showMsg('同步完成：成功 '+j.summary.ok+'，失败 '+j.summary.failed"
        "+'，未配置 '+j.summary.missing,false);"
        "setTimeout(function(){location.reload();},400);}catch(e){showMsg(e.message,true);}};",
        "document.getElementById('btn-refresh').onclick=function(){location.reload();};",
        "document.querySelectorAll('[data-mark]').forEach(function(b){b.onclick=async function(){"
        "try{await post('/api/mark',{channel:b.getAttribute('data-name'),"
        "claimed:b.getAttribute('data-mark')!=='1'});location.reload();}"
        "catch(e){showMsg(e.message,true);}};});",
        onboarding_js,
        exit_js,
         ("" if not is_local else
          "const lanBtn=document.getElementById('btn-lan');"
          "const lanPanel=document.getElementById('lan-panel');"
          "const lanSelWrap=document.getElementById('lan-ip-select-wrap');"
          "const lanSel=document.getElementById('lan-ip-select');"
          "function applyLan(j){"
          "lanBtn.dataset.on=j.enabled?'1':'0';"
          "lanBtn.textContent=j.enabled?'关闭手机访问':'手机访问';"
          "lanPanel.hidden=!j.enabled;"
          "if(j.enabled){"
          "document.getElementById('lan-qr').innerHTML=j.svg||'';"
          "document.getElementById('lan-link').textContent=j.url||'未能自动探测电脑IP，请在电脑上查看本机局域网IP后手动输入地址';"
          "document.getElementById('lan-code').textContent='临时验证码：'+j.code;"
          "document.getElementById('lan-tip').textContent="
          "j.lan_ip?('电脑局域网IP：'+j.lan_ip):'未能自动探测电脑IP';"
          "const cand=j.candidates||[];"
          "lanSel.innerHTML='';"
          "if(cand.length>1){"
          "cand.forEach(function(ip){const o=document.createElement('option');"
          "o.value=ip;o.textContent=ip;lanSel.appendChild(o);});"
          "lanSel.value=j.selected_ip||cand[0];lanSelWrap.hidden=false;"
          "}else{lanSelWrap.hidden=true;}"
          "}else{document.getElementById('lan-qr').innerHTML='';lanSelWrap.hidden=true;}}"
          "lanSel.onchange=async function(){"
          "try{const j=await post('/api/lan/select',{ip:this.value});applyLan(j);}"
          "catch(e){showMsg(e.message,true);}};"
          "lanBtn.onclick=async function(){"
          "try{const j=await post(this.dataset.on==='1'?'/api/lan/disable':'/api/lan/enable',{});"
          "applyLan(j);showMsg(j.enabled?'手机访问已开启，请用手机扫码':'手机访问已关闭，验证码已作废',false);}"
          "catch(e){showMsg(e.message,true);}};"
          "async function loadLan(){try{const j=await post('/api/lan/status',{});applyLan(j);}catch(e){}}"
          "loadLan();"
          "document.getElementById('btn-push').onclick=async function(){"
          "try{const j=await post('/api/push/now',{});"
         "showMsg(j.message,!j.ok);}catch(e){showMsg(e.message,true);}};"),
        ("" if not nas else
         "const nasBtn=document.getElementById('btn-nas-qr');"
         "const nasPanel=document.getElementById('nas-panel');"
         "async function loadNasInfo(){"
         "try{const r=await fetch('/api/nas/info');if(!r.ok)throw new Error('请先登录');"
         "const j=await r.json();"
         "document.getElementById('nas-qr').innerHTML=j.svg||'';"
         "document.getElementById('nas-link').textContent=j.url||'';"
         "nasPanel.hidden=false;}catch(e){showMsg(e.message,true);}}"
         "nasBtn.onclick=function(){if(nasPanel.hidden)loadNasInfo();else nasPanel.hidden=true;};"
         "document.getElementById('btn-nas-logout').onclick=async function(){"
         "try{await post('/api/nas/logout',{});location.href='/';}"
         "catch(e){showMsg(e.message,true);}};"),
        "</script>",
        "</div>", "</body>", "</html>",
    ]
    return "\n".join(parts)


def _console_direct_url(channel):
    """渠道控制台直达地址：只认 http/https，优先 console_url，其次 checkin_url/claim_url。

    自加渠道往往只有 claim_url（直达链接），照样能直达；没有合法链接返回空串。
    """
    for key in ("console_url", "checkin_url", "claim_url"):
        url = str((channel or {}).get(key) or "").strip()
        if url.startswith(("http://", "https://")):
            return url
    return ""


def _external_link_button(label, url, cls="console-direct"):
    """外链按钮：只认 http/https；非法链接直接不渲染，绝不放假按钮。

    target=_blank 新窗口打开并带 rel=noopener，避免新页面反向操作本页。
    """
    text = "" if url is None else str(url).strip()
    if not text.startswith(("http://", "https://")):
        return ""
    return ('<a class="%s" href="%s" target="_blank" rel="noopener">%s</a>'
            % (cls, html.escape(text, quote=True), html.escape(label)))


def _console_direct_button(channel):
    """配置页单渠道「控制台直达」按钮；无合法链接时渲染为空串。"""
    return _external_link_button("控制台直达", _console_direct_url(channel))


def render_config_html(local, base_channels=None, is_local=True, autostart=None):
    """配置页：表单字段 + 中文说明；密钥只显示尾号，输入框永远留空。

    每把钥匙说清「去哪拿 / 绑了有什么用 / 不绑有什么影响」；另含渠道管理
    （自加/删除/恢复默认）与 Server 酱微信推送设置。
    手机端不应进入本页（handler 已拒绝），这里再按 is_local 兜底隐藏。
    autostart 传入状态字典时（仅桌面本机模式）才显示「开机自动启动」开关；
    NAS / 手机端不传，整块不可见。
    """
    view = config_view(local)
    push = view["push"]
    effective = web_channels(base_channels or [], local)
    e = html.escape
    channel_mgr = (
        '<h2 class="section-title">渠道管理（预设只是示例，可自己加）</h2>'
        '<div class="notice">'
        '<p>上面的预设只是常用示例，不是全部。想盯的渠道不在列表里，就在下面自己加一个；'
        '不想要的可以删掉，删错了点「恢复默认预设」能把预设找回来。</p>'
        '<p>渠道清单只保存在本机 config.local.json，手机端不能增删。链接只支持 http/https；'
        '没有官方余额接口的渠道也能加，照样能提醒 + 直达。</p>'
        '</div>'
        '<section class="card">'
        '<div class="card-head"><h3>当前渠道</h3></div>'
        + "".join(
            '<div class="chan-row"><div><div class="chan-name">%s</div>'
            '<p class="chan-note">%s</p></div>'
            '<div class="chan-actions">%s'
            '<button type="button" class="danger-btn" data-del-chan="%s">删除</button></div></div>'
            % (e(c.get("name") or ""), e(c.get("notes") or c.get("quota") or "预设渠道"),
               _console_direct_button(c),
               e(c.get("name") or "", quote=True))
            for c in effective
        )
        + '<div class="btn-row" style="margin-top:.9rem">'
        '<button type="button" class="tool-btn" id="btn-restore-chans">恢复默认预设</button>'
        '</div></section>'
        '<form id="chanform">'
        '<section class="card">'
        '<div class="card-head"><h3>自己加一个渠道</h3></div>'
        '<div class="field"><label for="nc-name">渠道名称</label>'
        '<input id="nc-name" type="text" placeholder="例如：某某云免费额度"></div>'
        '<div class="field"><label for="nc-claim">直达链接</label>'
        '<p class="field-help">官方领取 / 控制台地址，须以 http:// 或 https:// 开头；没有就留空。</p>'
        '<input id="nc-claim" type="text" placeholder="https://...（可留空）"></div>'
        '<div class="field"><label for="nc-reset">重置规则</label>'
        '<p class="field-help">大白话写，例如「每日 00:00 重置」；没有就留空。</p>'
        '<input id="nc-reset" type="text" placeholder="可留空"></div>'
        '<div class="field"><label for="nc-notes">备注</label>'
        '<p class="field-help">规则来源、怎么领等；规则以官方页面为准。</p>'
        '<input id="nc-notes" type="text" placeholder="可留空"></div>'
        '<div class="btn-row"><button type="submit" class="tool-btn primary">添加渠道</button></div>'
        '</section></form>'
    ) if is_local else ""

    # 开机自动启动：只在桌面本机模式（传入 autostart 状态）显示；默认关。
    autostart_html = ""
    autostart_js = ""
    if isinstance(autostart, dict):
        supported = bool(autostart.get("supported"))
        enabled = bool(autostart.get("enabled"))
        state_text = "不支持" if not supported else ("已开启" if enabled else "未开启")
        disabled = " disabled" if not supported else ""
        autostart_html = (
            '<h2 class="section-title">开机自动启动（可选）</h2>'
            '<div class="notice">'
            '<p>开启后，每次开机都会自动在后台启动巡检台，不用再双击；把巡检台页面加入'
            '浏览器收藏夹，随时点开就能看。关闭后，需要每次手动双击「启动巡检台.bat」。</p>'
            '<p><strong>默认关闭</strong>，不会偷偷替你开启。仅 Windows 电脑本机可用；'
            '手机端和 NAS 版没有这个开关。</p>'
            '</div>'
            '<section class="card">'
            '<div class="card-head"><h3>开机自动启动</h3></div>'
            '<p class="field-status">当前状态：<strong id="autostart-state">%s</strong></p>'
            '<p class="field-help" id="autostart-note"%s>%s</p>'
            '<div class="btn-row">'
            '<button type="button" class="tool-btn primary" id="btn-autostart-on"%s>开启</button>'
            '<button type="button" class="danger-btn" id="btn-autostart-off"%s>关闭</button>'
            '</div>'
            '</section>'
        ) % (e(state_text), "" if not supported else " hidden",
             e(autostart.get("message") or ""), disabled, disabled)
        autostart_js = (
            "async function refreshAutostart(){"
            "try{const j=await fetch('/api/autostart/status').then(function(r){return r.json();});"
            "const s=document.getElementById('autostart-state');"
            "const n=document.getElementById('autostart-note');"
            "const on=document.getElementById('btn-autostart-on');"
            "const off=document.getElementById('btn-autostart-off');"
            "if(!j.supported){s.textContent='不支持';on.disabled=true;off.disabled=true;"
            "n.textContent=j.message||'';n.hidden=false;return;}"
            "s.textContent=j.enabled?'已开启':'未开启';"
            "}catch(e){}}"
            "async function setAutostart(v){"
            "try{const j=await post('/api/autostart',{enabled:v});"
            "showMsg(j.message,!j.ok);await refreshAutostart();}catch(e){showMsg(e.message,true);}}"
            "document.getElementById('btn-autostart-on').onclick=function(){setAutostart(true);};"
            "document.getElementById('btn-autostart-off').onclick=function(){setAutostart(false);};"
            "refreshAutostart();"
        )

    parts = _page_head("配置同步密钥 · 免费 AI 额度巡检台") + [
        '<div class="toolbar"><a class="tool-btn" href="/">← 返回巡检台</a></div>',
        '<h2 class="section-title">配置同步密钥</h2>',
        '<div class="notice">',
        '<p>只有想看真实余额的渠道才需要填。内容只保存在本机 config.local.json，'
        '不会上传，也不会回显到页面或报告。</p>',
        '<p>输入框<strong>留空表示不修改</strong>；已配置的密钥只显示「尾号 xxxx」。'
        '不知道令牌在哪拿，就去该平台控制台的 API 令牌/密钥页面创建。</p>',
        "</div>",
        '<form id="cfg">',
    ]
    for t in view["targets"]:
        parts.append('<section class="card">')
        parts.append('<div class="card-head"><h3>%s</h3></div>' % e(t["name"]))
        suffix = "（已内置，填好即可同步）" if t["builtin"] else "（自建/中转，填好后加入巡检）"
        parts.append('<p class="muted">适配器：%s%s</p>' % (e(t["adapter_label"]), e(suffix)))
        parts.append(
            '<dl class="detail-list">'
            '<div><dt>去哪拿</dt><dd>见下面每个字段的说明。</dd></div>'
            '<div><dt>绑了有啥用</dt><dd>%s</dd></div>'
            '<div><dt>不绑的影响</dt><dd>%s</dd></div>'
            '</dl>' % (e(t["purpose"]), e(t["no_bind"]))
        )
        for f in t["fields"]:
            fid = "f-%s-%s" % (t["key"], f["key"])
            parts.append('<div class="field">')
            parts.append('<label for="%s">%s</label>' % (e(fid, quote=True), e(f["label"])))
            parts.append('<p class="field-help">%s</p>' % e(f["help"]))
            parts.append('<p class="field-status">%s</p>' % e(f["status"]))
            parts.append(
                '<input id="%s" type="%s" data-key="%s" data-field="%s" '
                'placeholder="留空表示不修改" autocomplete="off">'
                % (e(fid, quote=True), "password" if f["secret"] else "text",
                   e(t["key"], quote=True), e(f["key"], quote=True))
            )
            parts.append("</div>")
        parts.append('<button type="button" class="danger-btn" data-clear="%s">'
                     '清除此渠道配置</button>' % e(t["key"], quote=True))
        parts.append("</section>")
    parts += [
        '<div class="toolbar" style="margin-top:1rem">',
        '<button type="submit" class="tool-btn primary">保存配置</button>',
        '<button type="button" class="danger-btn" id="clear-all">清除全部配置</button>',
        "</div>",
        "</form>",
        channel_mgr,
        autostart_html,
        ("<h2 class=\"section-title\">微信推送（Server 酱）</h2>"
         "<div class=\"notice\">"
         "<p>想在外面也能看到巡检摘要就靠它。到 sct.ftqq.com 用微信扫码登录，"
         "关注「方糖服务号」后复制 SendKey 粘贴到下面；<strong>免费版每天 5 条</strong>。</p>"
         "<p>SendKey 只保存在本机 config.local.json，页面只显示尾号，输入框不预填，"
         "留空表示不修改。推送内容只有日期、已领/未领计数和直达链接，"
         "绝不含密钥、SendKey 或余额数字。</p>"
         "</div>"
         "<form id=\"pushcfg\">"
         "<section class=\"card\">"
         "<div class=\"card-head\"><h3>Server 酱 SendKey</h3></div>"
         "<div class=\"btn-row\" style=\"margin:.2rem 0 .6rem\">%s</div>"
         "<p class=\"field-status\">%s</p>"
         "<div class=\"field\">"
         "<label for=\"f-sendkey\">SendKey</label>"
         "<p class=\"field-help\">到 sct.ftqq.com 微信扫码登录 → 关注方糖服务号 → 复制 SendKey 粘贴。</p>"
         "<input id=\"f-sendkey\" type=\"password\" placeholder=\"留空表示不修改\" autocomplete=\"off\">"
         "</div>"
         "<div class=\"field\">"
         "<label for=\"f-push-time\">每日定时推送</label>"
         "<p class=\"field-help\">勾选后，服务运行期间到点自动推一次，当天只推一次；关闭则 00:00 不推。</p>"
         "<label><input id=\"f-push-enabled\" type=\"checkbox\" %s style=\"width:auto;min-height:auto\"> 开启定时推送</label>"
         "<input id=\"f-push-time\" type=\"text\" value=\"%s\" placeholder=\"HH:MM，例如 09:00\">"
         "</div>"
         "<div class=\"btn-row\">"
         "<button type=\"submit\" class=\"tool-btn primary\">保存推送设置</button>"
         "<button type=\"button\" class=\"tool-btn\" id=\"btn-test-push\">测试推送</button>"
         "<button type=\"button\" class=\"danger-btn\" id=\"btn-clear-sendkey\">清除 SendKey</button>"
         "</div>"
         "</section>"
         "</form>") % (
             _external_link_button("打开 sct.ftqq.com 控制台", SERVERCHAN_CONSOLE_URL,
                                   cls="tool-btn console-direct"),
             ("已配置（尾号 %s）" % push["sendkey_tail"]) if push["sendkey_configured"] else "未配置",
             "checked" if push["enabled"] else "",
             e(push["time"], quote=True),
         ) if is_local else "",
        '<div class="msg" id="msg" hidden></div>',
        '<p class="foot">保存后回到巡检台点「同步余额」即可生效；密钥绝不写入报告、页面或日志。</p>',
        "<script>",
        _APP_JS_COMMON,
        autostart_js,
        "document.getElementById('cfg').onsubmit=async function(ev){ev.preventDefault();"
        "const data={};document.querySelectorAll('[data-key]').forEach(function(inp){"
        "const v=inp.value.trim();if(!v)return;const k=inp.getAttribute('data-key');"
        "const f=inp.getAttribute('data-field');(data[k]=data[k]||{})[f]=v;});"
        "try{await post('/api/config',{channels:data});"
        "showMsg('已保存，返回巡检台点「同步余额」即可生效',false);"
        "setTimeout(function(){location.reload();},600);}catch(e){showMsg(e.message,true);}};",
        "document.querySelectorAll('[data-clear]').forEach(function(b){b.onclick=async function(){"
        "if(!confirm('确定清除该渠道配置？'))return;"
        "try{await post('/api/config/clear',{channel:b.getAttribute('data-clear')});"
        "location.reload();}catch(e){showMsg(e.message,true);}};});",
        "document.getElementById('clear-all').onclick=async function(){"
        "if(!confirm('确定清除全部配置？'))return;"
        "try{await post('/api/config/clear',{all:true});location.reload();}"
        "catch(e){showMsg(e.message,true);}};",
        ("" if not is_local else
         "const pushForm=document.getElementById('pushcfg');"
         "if(pushForm){pushForm.onsubmit=async function(ev){ev.preventDefault();"
         "const key=document.getElementById('f-sendkey').value.trim();"
         "const data={enabled:document.getElementById('f-push-enabled').checked,"
         "time:document.getElementById('f-push-time').value.trim()};"
         "if(key)data.sendkey=key;"
         "try{const j=await post('/api/push/config',data);"
         "showMsg('推送设置已保存'+(j.config.push.sendkey_configured?'（SendKey 已配置）':''),false);"
         "setTimeout(function(){location.reload();},600);}catch(e){showMsg(e.message,true);}};"
         "document.getElementById('btn-test-push').onclick=async function(){"
         "try{const j=await post('/api/push/test',{});showMsg(j.message,!j.ok);}"
         "catch(e){showMsg(e.message,true);}};"
         "document.getElementById('btn-clear-sendkey').onclick=async function(){"
         "if(!confirm('确定清除 SendKey？'))return;"
         "try{const j=await post('/api/push/config',{clear_sendkey:true});"
         "showMsg('SendKey 已清除',false);"
         "setTimeout(function(){location.reload();},600);}catch(e){showMsg(e.message,true);}};}"),
        ("" if not is_local else
         "var chanForm=document.getElementById('chanform');"
         "if(chanForm){chanForm.onsubmit=async function(ev){ev.preventDefault();"
         "var d={name:document.getElementById('nc-name').value.trim(),"
         "claim_url:document.getElementById('nc-claim').value.trim(),"
         "reset_rule:document.getElementById('nc-reset').value.trim(),"
         "notes:document.getElementById('nc-notes').value.trim()};"
         "try{await post('/api/channels/add',d);location.reload();}catch(e){showMsg(e.message,true);}};"
         "document.querySelectorAll('[data-del-chan]').forEach(function(b){b.onclick=async function(){"
         "if(!confirm('确定删除渠道「'+b.getAttribute('data-del-chan')+'」？'))return;"
         "try{await post('/api/channels/delete',{name:b.getAttribute('data-del-chan')});"
         "location.reload();}catch(e){showMsg(e.message,true);}};});"
         "document.getElementById('btn-restore-chans').onclick=async function(){"
         "if(!confirm('确定恢复默认预设？被删掉的预设会回来，你自己加的渠道不受影响。'))return;"
         "try{await post('/api/channels/restore',{});location.reload();}catch(e){showMsg(e.message,true);}};}"),
        "</script>",
        "</div>", "</body>", "</html>",
    ]
    return "\n".join(parts)


# --------------------------------------------------------------------------
# 命令
# --------------------------------------------------------------------------

def cmd_report(args):
    channels = load_config(args.config)
    state = load_state(args.state)
    today = parse_date(args.date)
    md, _ = write_report(channels, state, today, args.out_md, args.out_html)
    print("已生成 %s 与 %s" % (args.out_md, args.out_html))
    print()
    print(md)
    return 0


def cmd_sync(args):
    channels = load_config(args.config)
    local = load_local_config(args.local_config)
    state = load_state(args.state)
    today = parse_date(args.date)
    secrets_by_name = local.get("channels", {})
    if not isinstance(secrets_by_name, dict):
        secrets_by_name = {}

    sync_state = {}
    ok_count = fail_count = missing_count = 0
    for channel in channels:
        name = channel["name"]
        if not channel.get("adapter"):
            continue
        cfg = dict(channel)
        cfg.update(secrets_by_name.get(name, {}) or {})
        result = fetch_balance(cfg)
        sync_state[name] = result.to_dict()
        if result.ok:
            ok_count += 1
            print("同步成功：%s，剩余 %s %s" % (name, _fmt_num(result.remaining), result.unit))
        elif _is_unconfigured(result):
            missing_count += 1
            print("未配置：%s（跳过同步，报告仍可生成）" % name, file=sys.stderr)
        else:
            fail_count += 1
            print("同步失败：%s（%s）" % (name, result.error), file=sys.stderr)

    configured = ok_count + fail_count + missing_count
    if configured == 0:
        print("提示：配置中没有需要同步的适配器，未发起任何请求；报告仍可生成。",
              file=sys.stderr)

    state["sync"] = sync_state  # 整体替换，清掉上次的成功记录，避免显示过期数据
    save_state(state, args.state)
    md, _ = write_report(channels, state, today, args.out_md, args.out_html)
    print("同步完成：成功 %d，失败 %d，未配置 %d；已更新 %s 与 %s" % (
        ok_count, fail_count, missing_count, args.out_md, args.out_html))
    print()
    print(md)
    return 0


def cmd_mark(args):
    channels = load_config(args.config)
    state = load_state(args.state)
    today = parse_date(args.date)
    names = [c["name"] for c in channels]
    if args.all:
        targets = names
    elif args.channel:
        targets = [n for n in names if n == args.channel]
        if not targets:
            targets = [n for n in names if args.channel in n]
        if not targets:
            print("未找到渠道：%s" % args.channel, file=sys.stderr)
            print("可用渠道：" + "、".join(names), file=sys.stderr)
            return 1
    else:
        print("请指定渠道名，或使用 --all 标记全部", file=sys.stderr)
        return 1
    for name in targets:
        mark_claimed(state, name, today)
    save_state(state, args.state)
    print("已标记 %s 已领：%s" % (today_str(today), "、".join(targets)))
    return 0


# --------------------------------------------------------------------------
# 本地服务：零依赖 http.server，默认只绑 127.0.0.1，POST 做 CSRF 校验
# --------------------------------------------------------------------------

def _hostname_of(host_header):
    """从 Host 头取主机名（去掉端口）；解析不出返回 None。"""
    try:
        return urllib.parse.urlparse("//" + str(host_header or "").strip()).hostname
    except Exception:
        return None


def _is_local_host(host_header):
    return _hostname_of(host_header) in LOCAL_HOSTS


def _is_local_origin(value):
    """Origin / Referer 是否来自本机（任意端口都算本机）。"""
    if not value:
        return False
    try:
        parsed = urllib.parse.urlparse(str(value).strip())
    except Exception:
        return False
    return parsed.scheme in ("http", "https") and parsed.hostname in LOCAL_HOSTS


def _ipv4_int(ip):
    """把点分十进制 IPv4 转成整数；非法地址返回 None。"""
    parts = str(ip).strip().split(".")
    if len(parts) != 4:
        return None
    try:
        octets = [int(p) for p in parts]
    except ValueError:
        return None
    if any(o < 0 or o > 255 for o in octets):
        return None
    return (octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]


def _lan_ip_priority(ip):
    """给出局域网候选的排序键；不是「真局域网」地址则返回 None（被排除）。

    排除：回环 127/8、链路本地 169.254/16、198.18.0.0/15（TUN/基准测试
    虚拟网卡段，常见如 198.18.0.1）、组播 224/4、保留 240/4 与 0/8。
    只认 RFC1918 私有段，并按「最像家庭 WiFi」排序：192.168.x.x > 10.x >
    172.16-31.x。公网地址不算局域网，不会被列出来。
    """
    n = _ipv4_int(ip)
    if n is None:
        return None
    a = (n >> 24) & 0xFF
    b = (n >> 16) & 0xFF
    if a == 0:                       # 0.0.0.0/8 保留
        return None
    if a == 127:                     # 回环
        return None
    if a == 169 and b == 254:        # 链路本地
        return None
    if a == 198 and b in (18, 19):   # 198.18.0.0/15 TUN 虚拟网卡 / 基准测试
        return None
    if 224 <= a <= 239:              # 组播
        return None
    if a >= 240:                     # 保留
        return None
    if a == 192 and b == 168:        # 家庭/小企业 WiFi 最常见
        return (0, n)
    if a == 10:                      # 大型内网
        return (1, n)
    if a == 172 and 16 <= b <= 31:   # 私有 B 类
        return (2, n)
    return None


def _enum_local_ipv4():
    """跨平台枚举本机所有 IPv4 地址（标准库，不装第三方包）。

    来源：getaddrinfo(gethostname) 与 gethostbyname_ex；再加 UDP connect
    探测结果作候选之一（仅让内核选出口网卡，不真正发包）。可能含虚拟网卡
    /回环等地址，由 candidate_lan_ips() 统一过滤。单独成函数便于测试注入。
    """
    found = []
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM):
            ip = info[4][0]
            if ip:
                found.append(ip)
        for ip in socket.gethostbyname_ex(host)[2]:
            if ip:
                found.append(ip)
    except Exception:
        pass
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.0.2.1", 9))  # 文档保留地址，仅用于选出口网卡
        ip = sock.getsockname()[0]
        if ip:
            found.append(ip)
    except Exception:
        pass
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass
    return found


def candidate_lan_ips():
    """本机真局域网 IPv4 候选，按优先级排序并去重。

    一个都没有时返回空列表（不编地址，页面如实提示手动查看）。
    """
    ranked = {}
    for ip in _enum_local_ipv4():
        key = _lan_ip_priority(ip)
        if key is not None and (ip not in ranked or key < ranked[ip]):
            ranked[ip] = key
    return [ip for ip, _ in sorted(ranked.items(), key=lambda kv: kv[1])]


def detect_lan_ip():
    """返回排序后最像家庭局域网的本机 IP；无真局域网则返回空串。"""
    candidates = candidate_lan_ips()
    return candidates[0] if candidates else ""


def local_host_allowlist():
    """局域网模式允许访问的 Host：本机名 + 本机所有局域网候选 IP + 主机名。"""
    hosts = set(LOCAL_HOSTS)
    try:
        hosts.add(socket.gethostname())
        hosts.add(socket.gethostname().lower())
        for info in socket.gethostbyname_ex(socket.gethostname())[2]:
            hosts.add(info)
    except Exception:
        pass
    for ip in candidate_lan_ips():
        hosts.add(ip)
    return hosts


def _env_truthy(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _nas_mode_enabled(args=None):
    """命令行 --nas 或环境变量 QUOTA_WATCH_NAS=1 任一命中即为 NAS 模式。"""
    if args is not None and getattr(args, "nas", False):
        return True
    return _env_truthy(os.environ.get(NAS_MODE_ENV))


def _serve_paths(args, nas=None, data_dir=""):
    """返回 (config, local, state) 三路径。

    NAS 模式且给了数据目录时，密钥与状态都落到数据目录，容器重建不丢；
    桌面模式原样返回命令行路径，行为零改动。
    """
    if nas is None:
        nas = _nas_mode_enabled(args)
    if nas and data_dir:
        return (args.config,
                os.path.join(data_dir, "config.local.json"),
                os.path.join(data_dir, "state.json"))
    return args.config, args.local_config, args.state


def _resolve_data_dir(args=None):
    """数据目录：命令行 --data-dir > 环境变量 > 空（当前目录）。"""
    cli = getattr(args, "data_dir", "") if args is not None else ""
    return str(cli or os.environ.get(NAS_DATA_DIR_ENV) or "").strip()


def _new_admin_code():
    """一次性初始化码：和验证码同字符集，去掉易混字符，方便从日志抄到页面。"""
    return "".join(secrets.choice(ACCESS_CODE_CHARS) for _ in range(INIT_CODE_LEN))


def _nas_host_name_allowed(host_name):
    """NAS 模式 Host 白名单：本机名 + RFC1918 私有 IPv4 + .local 局域网主机名。

    公网域名一律拒绝（防 DNS 重绑定：域名 A 记录指向 127.0.0.1 也不放行）。
    """
    if not host_name:
        return False
    name = host_name.strip().rstrip(".").lower()
    if name in LOCAL_HOSTS:
        return True
    if _lan_ip_priority(name) is not None:      # 10/8、172.16/12、192.168/16
        return True
    try:
        own = socket.gethostname().lower()
    except Exception:
        own = ""
    if name == own:
        return True
    return name.endswith(".local")


def _nas_host_ok(host_header):
    host_name = _hostname_of(host_header)
    return _nas_host_name_allowed(host_name)


def _nas_csrf_ok(headers):
    """NAS 模式同源校验：有 Origin/Referer 且主机名与 Host 一致才算同源。

    没有任何来源头的 POST 一律拒绝；不退回「本机就放行」的宽松规则。
    """
    host_name = _hostname_of(headers.get("Host"))
    if not _nas_host_name_allowed(host_name):
        return False
    checked = False
    for value in (headers.get("Origin"), headers.get("Referer")):
        if not value:
            continue
        checked = True
        try:
            parsed = urllib.parse.urlparse(str(value).strip())
        except Exception:
            return False
        if parsed.scheme not in ("http", "https"):
            return False
        if parsed.hostname != host_name:
            return False
    return checked


class AdminAuth:
    """NAS 模式管理员口令鉴权：加盐哈希落盘、会话在内存、失败限速。

    只存 salt + pbkdf2 哈希到 admin.json，绝不存明文、绝不回显。
    初始化码只在内存里，首次启动生成并打到 stdout；初始化成功后立即作废；
    未初始化就重启会重新生成新码（旧码失效）。
    """

    def __init__(self, path, fail_delay=None, max_failures=None, lock_seconds=None):
        self.path = path
        self.fail_delay = (ADMIN_FAIL_DELAY if fail_delay is None
                           else float(fail_delay))
        self.max_failures = (ADMIN_MAX_FAILURES if max_failures is None
                             else int(max_failures))
        self.lock_seconds = (ADMIN_LOCK_SECONDS if lock_seconds is None
                             else float(lock_seconds))
        self.salt = b""
        self.hash_hex = ""
        self.iterations = ADMIN_PBKDF2_ROUNDS
        self.failures = 0
        self.locked_until = 0.0
        self.sessions = {}                 # token -> 绝对过期时间（time.time）
        self.init_code = ""
        self._load()
        if not self.initialized():
            self.init_code = _new_admin_code()

    # -- 持久化 ---------------------------------------------------------
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        try:
            self.salt = bytes.fromhex(str(data.get("salt") or ""))
        except ValueError:
            self.salt = b""
        self.hash_hex = str(data.get("hash") or "")
        try:
            self.iterations = int(data.get("iterations") or ADMIN_PBKDF2_ROUNDS)
        except (TypeError, ValueError):
            self.iterations = ADMIN_PBKDF2_ROUNDS

    def _save(self):
        payload = {"algo": "pbkdf2_sha256", "iterations": self.iterations,
                   "salt": self.salt.hex(), "hash": self.hash_hex}
        directory = os.path.dirname(os.path.abspath(self.path))
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(payload, f)
            f.write("\n")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def initialized(self):
        return bool(self.salt and self.hash_hex)

    @staticmethod
    def _hash(password, salt, iterations):
        return hashlib.pbkdf2_hmac(
            "sha256", str(password).encode("utf-8"), salt, iterations).hex()

    # -- 限速 -----------------------------------------------------------
    def _rate_ok(self):
        now = time.time()
        if now < self.locked_until:
            return False
        if self.locked_until and now >= self.locked_until:
            self.locked_until = 0.0
            self.failures = 0
        return True

    def _fail(self):
        self.failures += 1
        if self.fail_delay > 0:
            time.sleep(self.fail_delay)
        if self.failures >= self.max_failures:
            self.locked_until = time.time() + self.lock_seconds
            self.failures = 0

    def _pass(self):
        self.failures = 0
        self.locked_until = 0.0

    # -- 初始化与登录 ---------------------------------------------------
    def initialize(self, code, password):
        """校验一次性初始化码并设置管理员口令；成功返回 True。"""
        if self.initialized() or not self._rate_ok():
            return False
        if not self.init_code or not hmac.compare_digest(str(code or ""), self.init_code):
            self._fail()
            return False
        password = str(password or "")
        if len(password) < ADMIN_MIN_PASSWORD_LEN:
            self._fail()
            return False
        self.salt = secrets.token_bytes(16)
        self.hash_hex = self._hash(password, self.salt, self.iterations)
        self._save()
        self.init_code = ""            # 用后即失效
        self._pass()
        return True

    def login(self, password):
        """校验管理员口令；成功创建会话返回 token，失败返回空串。"""
        if not self.initialized() or not self._rate_ok():
            return ""
        if not hmac.compare_digest(
                self._hash(password or "", self.salt, self.iterations), self.hash_hex):
            self._fail()
            return ""
        self._pass()
        return self._new_session()

    def _new_session(self):
        token = secrets.token_urlsafe(32)
        self.sessions[token] = time.time() + ADMIN_SESSION_SECONDS
        return token

    def authorized(self, token):
        if not self.initialized() or not token:
            return False
        expiry = self.sessions.get(token)
        if not expiry:
            return False
        if time.time() >= expiry:
            self.sessions.pop(token, None)
            return False
        return True

    def logout(self, token):
        self.sessions.pop(token, None)

    def status(self):
        """给登录页/前端的极简状态：是否已完成初始化（不含任何口令/码）。"""
        return {"initialized": self.initialized(),
                "need_init": not self.initialized()}


@dataclass
class RuntimeState:
    """服务运行期状态：手机访问开关、验证码、候选 IP 与选择（不落盘）。"""

    lan_enabled: bool = False
    access_code: str = ""
    allowed_hosts: set = field(default_factory=local_host_allowlist)
    lan_candidates: list = field(default_factory=candidate_lan_ips)
    selected_lan_ip: str = ""
    desired_host: str = "127.0.0.1"
    current_port: int = DEFAULT_PORT
    stop_requested: bool = False
    last_push_date: str = ""

    def enable_lan(self):
        self.lan_enabled = True
        self.access_code = _new_access_code()
        self.desired_host = "0.0.0.0"
        self.lan_candidates = candidate_lan_ips()
        best = detect_lan_ip()
        # detect_lan_ip 是权威「最佳候选」；极端情况（测试注入/竞态）下若它
        # 不在枚举列表里，补到首位，保证页面默认选中的就是它。
        if best and best not in self.lan_candidates:
            self.lan_candidates.insert(0, best)
        self.selected_lan_ip = best or (
            self.lan_candidates[0] if self.lan_candidates else "")
        for ip in self.lan_candidates:  # Host 允许列表包含所有候选 IP
            self.allowed_hosts.add(ip)
        return self.access_code

    def disable_lan(self):
        self.lan_enabled = False
        self.access_code = ""  # 旧验证码与 cookie 立即作废
        self.desired_host = "127.0.0.1"
        self.selected_lan_ip = ""

    def select_lan_ip(self, ip):
        """切换选中的候选 IP；只接受候选列表内的地址，只存运行期。"""
        if ip in self.lan_candidates:
            self.selected_lan_ip = ip
            return True
        return False

    def lan_url(self):
        ip = self.selected_lan_ip or (
            self.lan_candidates[0] if self.lan_candidates else detect_lan_ip())
        if not ip:
            return ""
        return "http://%s:%d/?code=%s" % (ip, self.current_port, self.access_code)

    def lan_status(self):
        """统一的状态载荷：候选列表、当前选中 IP、二维码与链接。"""
        url = self.lan_url() if self.lan_enabled else ""
        return {
            "ok": True,
            "enabled": self.lan_enabled,
            "code": self.access_code if self.lan_enabled else "",
            "url": url,
            "svg": qr_svg(url) if url else "",
            "lan_ip": self.selected_lan_ip if self.lan_enabled else detect_lan_ip(),
            "candidates": list(self.lan_candidates) if self.lan_enabled else candidate_lan_ips(),
            "selected_ip": self.selected_lan_ip if self.lan_enabled else "",
        }


def _new_access_code():
    """8 位字母数字验证码（避开 I/O/0/1 等易混字符）。"""
    return "".join(secrets.choice(ACCESS_CODE_CHARS) for _ in range(ACCESS_CODE_LEN))


def _csrf_ok(headers, host_header=None, lan_enabled=False, allowed_hosts=None):
    """POST 的 Origin / Referer 校验。

    - 本机模式：必须来自本机来源（任意本机端口）。
    - 局域网模式：本机请求维持本机规则；局域网请求的 Origin 主机必须与 Host
      一致且在本机允许列表内（同源），仍拒绝跨站 POST。
    没有任何来源头的请求一律拒绝（无 Cookie 环境，不构成 CSRF）。
    """
    origin = headers.get("Origin")
    referer = headers.get("Referer")
    checked = False
    host_name = _hostname_of(host_header)
    lan_request = bool(lan_enabled and host_name and host_name not in LOCAL_HOSTS)
    for value in (origin, referer):
        if not value:
            continue
        checked = True
        try:
            parsed = urllib.parse.urlparse(str(value).strip())
        except Exception:
            return False
        if parsed.scheme not in ("http", "https"):
            return False
        src = parsed.hostname
        if lan_request:
            if src != host_name or src not in (allowed_hosts or set()):
                return False
        elif src not in LOCAL_HOSTS:
            return False
    return checked


# --------------------------------------------------------------------------
# 开机自动启动（可选）：Windows 用户启动文件夹里的快捷方式
#
# 只在用户明确点「开启」时才创建快捷方式，默认关闭、绝不偷偷开启。
# 状态完全以快捷方式文件是否存在为准，不额外落盘、不写注册表。
# 路径一律通过环境变量传给 PowerShell，避免参数注入；空格/中文路径可用。
# --------------------------------------------------------------------------

def default_startup_dir():
    """Windows 用户启动文件夹；非 Windows 或缺 APPDATA 返回 None（不支持）。"""
    if sys.platform != "win32":
        return None
    appdata = os.environ.get("APPDATA") or ""
    if not appdata:
        return None
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu",
                        "Programs", "Startup")


def resolve_startup_dir(startup_dir=None):
    """解析启动文件夹：显式注入 > 环境变量覆盖 > 平台默认值。"""
    if startup_dir:
        return os.fspath(startup_dir)
    override = os.environ.get(AUTOSTART_DIR_ENV) or ""
    if override:
        return override
    return default_startup_dir()


def autostart_supported(startup_dir=None):
    """能否设置开机启动：能解析出启动文件夹即支持（测试可注入路径）。"""
    return bool(resolve_startup_dir(startup_dir))


def _powershell_shortcut_command(lnk_path, target, workdir, description=""):
    """纯函数：构造 PowerShell 建 .lnk 的命令与环境变量。

    所有路径/文案都走 $env: 变量，不拼进脚本字符串——既防注入，也天然支持
    空格与中文路径。调用方用 subprocess 以列表参数执行，不经 shell。
    """
    script = (
        "$ErrorActionPreference='Stop';"
        "$sh=New-Object -ComObject WScript.Shell;"
        "$lnk=$sh.CreateShortcut($env:QW_LNK_PATH);"
        "$lnk.TargetPath=$env:QW_LNK_TARGET;"
        "$lnk.WorkingDirectory=$env:QW_LNK_WORKDIR;"
        "$lnk.Description=$env:QW_LNK_DESC;"
        "$lnk.Save()"
    )
    env = dict(os.environ)
    env.update({
        "QW_LNK_PATH": lnk_path,
        "QW_LNK_TARGET": target,
        "QW_LNK_WORKDIR": workdir,
        "QW_LNK_DESC": description,
    })
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env


def _write_lnk(lnk_path, target, workdir, description="免费 AI 额度巡检台"):
    """零依赖：调用系统自带 PowerShell 的 WScript.Shell COM 创建快捷方式。"""
    cmd, env = _powershell_shortcut_command(lnk_path, target, workdir, description)
    result = subprocess.run(cmd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=30)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(detail or ("PowerShell 退出码 %d" % result.returncode))


def autostart_status(startup_dir=None):
    """状态回读：supported / enabled（快捷方式是否存在）/ message。"""
    folder = resolve_startup_dir(startup_dir)
    if not folder:
        return {"ok": True, "supported": False, "enabled": False,
                "message": AUTOSTART_UNSUPPORTED_MSG}
    lnk = os.path.join(folder, AUTOSTART_LNK_NAME)
    return {"ok": True, "supported": True, "enabled": os.path.isfile(lnk),
            "message": ""}


def autostart_enable(startup_dir=None, app_dir=None):
    """开启：在启动文件夹创建指向本目录启动脚本的快捷方式。返回 (ok, 文案)。"""
    folder = resolve_startup_dir(startup_dir)
    if not folder:
        return False, AUTOSTART_UNSUPPORTED_MSG
    app = app_dir or os.path.dirname(os.path.abspath(__file__))
    bat = os.path.join(app, AUTOSTART_BAT_NAME)
    if not os.path.isfile(bat):
        return False, "找不到启动脚本「%s」，无法设置开机自动启动。" % AUTOSTART_BAT_NAME
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return False, "无法访问启动文件夹：%s" % exc
    lnk = os.path.join(folder, AUTOSTART_LNK_NAME)
    try:
        _write_lnk(lnk, bat, app)
    except Exception as exc:
        return False, "创建开机启动快捷方式失败：%s" % exc
    return True, "已开启开机自动启动：以后每次开机都会自动在后台打开巡检台。"


def autostart_disable(startup_dir=None):
    """关闭：只删除本程序那一个快捷方式，不碰启动文件夹里别人的东西。"""
    folder = resolve_startup_dir(startup_dir)
    if not folder:
        return False, AUTOSTART_UNSUPPORTED_MSG
    lnk = os.path.join(folder, AUTOSTART_LNK_NAME)
    if os.path.isfile(lnk):
        try:
            os.remove(lnk)
        except OSError as exc:
            return False, "删除开机启动快捷方式失败：%s" % exc
    return True, "已关闭开机自动启动：以后需每次双击「%s」启动。" % AUTOSTART_BAT_NAME


@dataclass
class ServeContext:
    """本地服务共享的运行上下文（路径由命令行参数指定，默认当前目录）。"""

    config_path: str = DEFAULT_CONFIG
    local_path: str = DEFAULT_LOCAL_CONFIG
    state_path: str = DEFAULT_STATE
    port: int = DEFAULT_PORT
    runtime: RuntimeState = field(default_factory=RuntimeState)
    nas_mode: bool = False
    data_dir: str = ""
    admin: object = None            # NAS 模式：AdminAuth 实例
    nas_base_url: str = ""          # NAS 局域网地址（由访问 Host 推导，不含口令）
    app_dir: str = ""               # 程序目录（开机启动 .lnk 的目标/工作目录）
    startup_dir: str = ""           # 启动文件夹覆盖（空=按平台解析；测试注入用）

    def base_channels(self):
        return load_config(self.config_path)

    def channels(self):
        return web_channels(self.base_channels(), load_local_config(self.local_path))

    def state(self):
        return load_state(self.state_path)


def _make_handler(ctx):
    """每次请求由 http.server 构造 handler，这里用闭包把 ctx 传进去。"""

    class LocalHandler(http.server.BaseHTTPRequestHandler):
        server_version = "QuotaWatchLocal/1.0"

        def log_message(self, fmt, *args):
            return  # 不记任何请求日志：避免令牌/参数经日志泄漏

        def _out(self, status, body, ctype):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for cookie in getattr(self, "_cookies", []):
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status=200):
            self._out(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                      "application/json; charset=utf-8")

        def _html(self, text, status=200):
            self._out(status, text.encode("utf-8"), "text/html; charset=utf-8")

        def _body(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                return {}
            if length <= 0 or length > 1048576:
                return {}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                return {}
            return data if isinstance(data, dict) else {}

        def _cookie_value(self, name):
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                key, _, value = part.strip().partition("=")
                if key == name:
                    return urllib.parse.unquote(value)
            return ""

        def _set_access_cookie(self, code):
            if not hasattr(self, "_cookies"):
                self._cookies = []
            self._cookies.append(
                "%s=%s; Path=/; HttpOnly; SameSite=Lax" % (ACCESS_COOKIE, code))

        def _host_ok(self):
            # 防 DNS 重绑定：本机模式只认本机名；局域网模式再放行本机局域网 IP
            host = self.headers.get("Host")
            hostname = _hostname_of(host)
            if hostname in LOCAL_HOSTS:
                return True
            rt = ctx.runtime
            return bool(rt and rt.lan_enabled and hostname in rt.allowed_hosts)

        def _phone_authorized(self):
            """非本机 Host 必须带正确验证码（code 参数或 HttpOnly cookie）。"""
            if _is_local_host(self.headers.get("Host")):
                return True  # 电脑本机访问永远不需要验证码
            rt = ctx.runtime
            if not rt or not rt.lan_enabled:
                return False
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            provided = (query.get("code") or [""])[0]
            if provided and provided == rt.access_code:
                self._set_access_cookie(rt.access_code)
                return True
            return bool(self._cookie_value(ACCESS_COOKIE) == rt.access_code and rt.access_code)

        def _local_only(self):
            """配置 / 推送 / 局域网开关相关端点只允许本机操作。"""
            if not _is_local_host(self.headers.get("Host")):
                self._json({"ok": False, "error": "该操作只允许在本机进行"}, 403)
                return False
            return True

        def _csrf(self):
            rt = ctx.runtime
            return _csrf_ok(self.headers, self.headers.get("Host"),
                            bool(rt and rt.lan_enabled),
                            rt.allowed_hosts if rt else set())

        # ---------------- NAS 模式：管理员口令鉴权（桌面模式不经过这些分支） ----------------
        def _nas_authed(self):
            admin = ctx.admin
            return bool(admin and admin.authorized(self._cookie_value(ADMIN_COOKIE)))

        def _set_admin_cookie(self, token):
            if not hasattr(self, "_cookies"):
                self._cookies = []
            self._cookies.append(
                "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d"
                % (ADMIN_COOKIE, token, ADMIN_SESSION_SECONDS))

        def _nas_base_url(self):
            """NAS 局域网地址：只取 Host，不含任何初始化码/口令。可用环境变量显式覆盖。"""
            override = str(os.environ.get("QUOTA_WATCH_LAN_URL") or "").strip()
            if override:
                return override.rstrip("/")
            return "http://" + str(self.headers.get("Host") or "").strip()

        def _nas_info(self):
            url = self._nas_base_url() + "/"
            return {"ok": True, "url": url, "svg": qr_svg(url)}

        def _nas_get(self):
            path = urllib.parse.urlparse(self.path).path
            if not _nas_host_ok(self.headers.get("Host")):
                self._json({"ok": False, "error": "只接受局域网地址访问"}, 403)
                return
            admin = ctx.admin
            if not self._nas_authed():
                # 未登录（含未完成初始化）时只能看到登录页
                need_init = bool(admin and not admin.initialized())
                self._html(render_login_html(need_init))
                return
            if path in ("/", "/index.html"):
                self._html(render_app_html(ctx.channels(), ctx.state(),
                                           is_local=True, nas=True))
            elif path == "/config":
                self._html(render_config_html(
                    load_local_config(ctx.local_path), ctx.base_channels(),
                    is_local=True, autostart=None))  # NAS 常开版不显示开机启动开关
            elif path == "/api/state":
                self._json(build_view(ctx.channels(), ctx.state()))
            elif path == "/api/config":
                self._json(config_view(load_local_config(ctx.local_path)))
            elif path == "/api/nas/info":
                self._json(self._nas_info())
            elif path == "/api/nas/status":
                self._json(admin.status())
            else:
                self._json({"ok": False, "error": "页面不存在"}, 404)

        def _nas_post(self):
            path = urllib.parse.urlparse(self.path).path
            if not _nas_host_ok(self.headers.get("Host")):
                self._json({"ok": False, "error": "只接受局域网地址访问"}, 403)
                return
            if not _nas_csrf_ok(self.headers):
                self._json({"ok": False, "error": "跨站请求被拒绝，请从巡检台页面操作"}, 403)
                return
            admin = ctx.admin
            data = self._body()

            if path == "/api/exit":
                # NAS 是常开模式，没有退出按钮，也不提供退出接口
                self._json({"ok": False,
                            "error": "NAS 常开模式不支持退出，请在 NAS 上停止容器"}, 403)
                return

            # 初始化与登录不需要已登录，但同样过 Host / 同源校验
            if path == "/api/nas/init":
                if not admin or admin.initialized():
                    self._json({"ok": False, "error": "管理员口令已设置，请直接登录"}, 409)
                    return
                if not admin.initialize(data.get("code"), data.get("password")):
                    self._json({"ok": False, "error": "初始化码或口令不合法，请重试"}, 403)
                    return
                self._set_admin_cookie(admin.login(str(data.get("password") or "")))
                self._json({"ok": True})
                return
            if path == "/api/nas/login":
                if not admin or not admin.initialized():
                    self._json({"ok": False, "error": "请先用初始化码设置管理员口令"}, 409)
                    return
                token = admin.login(data.get("password"))
                if not token:
                    self._json({"ok": False, "error": "口令错误或操作过于频繁，请稍后重试"}, 403)
                    return
                self._set_admin_cookie(token)
                self._json({"ok": True})
                return

            if not self._nas_authed():
                self._json({"ok": False, "error": "请先登录管理员口令"}, 401)
                return

            elif path == "/api/nas/logout":
                admin.logout(self._cookie_value(ADMIN_COOKIE))
                self._json({"ok": True})

            elif path == "/api/mark":
                channels = ctx.channels()
                name = data.get("channel")
                if name not in {c["name"] for c in channels}:
                    self._json({"ok": False, "error": "未知渠道"}, 400)
                    return
                state = ctx.state()
                if bool(data.get("claimed", True)):
                    mark_claimed(state, name)
                else:
                    _unmark(state, name)
                save_state(state, ctx.state_path)
                self._json({"ok": True, "state": build_view(channels, state)})

            elif path == "/api/sync":
                channels = ctx.channels()
                summary, sync_state = web_sync(channels, load_local_config(ctx.local_path))
                state = ctx.state()
                state["sync"] = sync_state
                save_state(state, ctx.state_path)
                self._json({"ok": True, "summary": summary,
                            "state": build_view(channels, state)})

            elif path == "/api/config":
                updates = data.get("channels")
                if not isinstance(updates, dict):
                    self._json({"ok": False, "error": "配置格式错误"}, 400)
                    return
                local = save_web_config(ctx.local_path, updates)
                self._json({"ok": True, "config": config_view(local)})

            elif path == "/api/config/clear":
                all_clear = bool(data.get("all"))
                key = data.get("channel")
                if not all_clear and key not in _target_keys():
                    self._json({"ok": False, "error": "未知渠道"}, 400)
                    return
                local = clear_web_config(ctx.local_path, None if all_clear else key, all_clear)
                self._json({"ok": True, "config": config_view(local)})

            elif path == "/api/onboarding/done":
                mark_onboarding_done(ctx.state_path)
                self._json({"ok": True})

            elif path == "/api/channels/add":
                _, err = add_channel(ctx.base_channels(), ctx.local_path, data)
                if err:
                    self._json({"ok": False, "error": err}, 400)
                    return
                self._json({"ok": True,
                            "channels": [c["name"] for c in ctx.channels()]})

            elif path == "/api/channels/delete":
                _, err = delete_channel(ctx.base_channels(), ctx.local_path,
                                        data.get("name"))
                if err:
                    self._json({"ok": False, "error": err}, 400)
                    return
                self._json({"ok": True,
                            "channels": [c["name"] for c in ctx.channels()]})

            elif path == "/api/channels/restore":
                restore_default_channels(ctx.local_path)
                self._json({"ok": True,
                            "channels": [c["name"] for c in ctx.channels()]})

            elif path == "/api/push/config":
                local = save_push_config(ctx.local_path, data)
                self._json({"ok": True, "config": config_view(local)})

            elif path in ("/api/push/test", "/api/push/now"):
                local = load_local_config(ctx.local_path)
                push = local.get("push") if isinstance(local.get("push"), dict) else {}
                sendkey = str(push.get("sendkey") or "").strip()
                if not sendkey:
                    self._json({"ok": False, "error": "未配置 SendKey，请先在配置页填写"})
                    return
                if path == "/api/push/test":
                    title, desp = "测试推送 · 免费AI额度巡检", (
                        "# 测试推送\n\n这是一条来自免费 AI 额度巡检台的测试消息。\n\n"
                        "如果你收到了，说明 Server 酱配置成功。")
                else:
                    title, desp = build_push_content(ctx.channels(), ctx.state())
                ok, message = send_serverchan(sendkey, title, desp)
                self._json({"ok": ok, "message": message})

            else:
                self._json({"ok": False, "error": "接口不存在"}, 404)

        def do_GET(self):
            self._cookies = []
            if ctx.nas_mode:
                return self._nas_get()
            if not self._host_ok():
                self._json({"ok": False, "error": "只接受本机访问"}, 403)
                return
            if not self._phone_authorized():
                self._json({"ok": False, "error": "验证码错误或缺失"}, 403)
                return
            host = self.headers.get("Host")
            is_local = _is_local_host(host)
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                channels = ctx.channels()
                self._html(render_app_html(channels, ctx.state(), is_local=is_local))
            elif path == "/config":
                if not self._local_only():
                    return
                self._html(render_config_html(
                    load_local_config(ctx.local_path), ctx.base_channels(),
                    is_local=is_local,
                    autostart=autostart_status(ctx.startup_dir) if is_local else None))
            elif path == "/api/state":
                channels = ctx.channels()
                self._json(build_view(channels, ctx.state()))
            elif path == "/api/config":
                if not self._local_only():
                    return
                self._json(config_view(load_local_config(ctx.local_path)))
            elif path == "/api/lan/status":
                if not self._local_only():
                    return
                self._json(ctx.runtime.lan_status())
            elif path == "/api/autostart/status":
                if not self._local_only():
                    return
                self._json(autostart_status(ctx.startup_dir))
            else:
                self._json({"ok": False, "error": "页面不存在"}, 404)

        def do_POST(self):
            self._cookies = []
            if ctx.nas_mode:
                return self._nas_post()
            path = urllib.parse.urlparse(self.path).path
            if not self._host_ok():
                self._json({"ok": False, "error": "只接受本机访问"}, 403)
                return
            if not self._phone_authorized():
                self._json({"ok": False, "error": "验证码错误或缺失"}, 403)
                return
            if not self._csrf():
                self._json({"ok": False,
                            "error": "跨站请求被拒绝，请从本机巡检台页面操作"}, 403)
                return
            data = self._body()
            rt = ctx.runtime
            if path == "/api/mark":
                channels = ctx.channels()
                name = data.get("channel")
                if name not in {c["name"] for c in channels}:
                    self._json({"ok": False, "error": "未知渠道"}, 400)
                    return
                state = ctx.state()
                if bool(data.get("claimed", True)):
                    mark_claimed(state, name)
                else:
                    _unmark(state, name)
                save_state(state, ctx.state_path)
                self._json({"ok": True, "state": build_view(channels, state)})
            elif path == "/api/sync":
                channels = ctx.channels()
                summary, sync_state = web_sync(channels, load_local_config(ctx.local_path))
                state = ctx.state()
                state["sync"] = sync_state  # 整体替换，避免显示过期成功记录
                save_state(state, ctx.state_path)
                self._json({"ok": True, "summary": summary,
                            "state": build_view(channels, state)})
            elif path == "/api/config":
                if not self._local_only():
                    return
                updates = data.get("channels")
                if not isinstance(updates, dict):
                    self._json({"ok": False, "error": "配置格式错误"}, 400)
                    return
                local = save_web_config(ctx.local_path, updates)
                self._json({"ok": True, "config": config_view(local)})
            elif path == "/api/config/clear":
                if not self._local_only():
                    return
                all_clear = bool(data.get("all"))
                key = data.get("channel")
                if not all_clear and key not in _target_keys():
                    self._json({"ok": False, "error": "未知渠道"}, 400)
                    return
                local = clear_web_config(ctx.local_path, None if all_clear else key, all_clear)
                self._json({"ok": True, "config": config_view(local)})
            elif path == "/api/onboarding/done":
                if not self._local_only():
                    return
                mark_onboarding_done(ctx.state_path)
                self._json({"ok": True})
            elif path == "/api/channels/add":
                if not self._local_only():
                    return
                _, err = add_channel(ctx.base_channels(), ctx.local_path, data)
                if err:
                    self._json({"ok": False, "error": err}, 400)
                    return
                self._json({"ok": True,
                            "channels": [c["name"] for c in ctx.channels()]})
            elif path == "/api/channels/delete":
                if not self._local_only():
                    return
                _, err = delete_channel(ctx.base_channels(), ctx.local_path,
                                        data.get("name"))
                if err:
                    self._json({"ok": False, "error": err}, 400)
                    return
                self._json({"ok": True,
                            "channels": [c["name"] for c in ctx.channels()]})
            elif path == "/api/channels/restore":
                if not self._local_only():
                    return
                restore_default_channels(ctx.local_path)
                self._json({"ok": True,
                            "channels": [c["name"] for c in ctx.channels()]})
            elif path == "/api/push/config":
                if not self._local_only():
                    return
                local = save_push_config(ctx.local_path, data)
                self._json({"ok": True, "config": config_view(local)})
            elif path == "/api/push/test":
                if not self._local_only():
                    return
                local = load_local_config(ctx.local_path)
                push = local.get("push") if isinstance(local.get("push"), dict) else {}
                sendkey = str(push.get("sendkey") or "").strip()
                if not sendkey:
                    self._json({"ok": False, "error": "未配置 SendKey，请先在配置页填写"})
                    return
                title, desp = "测试推送 · 免费AI额度巡检", (
                    "# 测试推送\n\n这是一条来自免费 AI 额度巡检台的测试消息。\n\n"
                    "如果你收到了，说明 Server 酱配置成功。")
                ok, message = send_serverchan(sendkey, title, desp)
                self._json({"ok": ok, "message": message})
            elif path == "/api/push/now":
                if not self._local_only():
                    return
                local = load_local_config(ctx.local_path)
                push = local.get("push") if isinstance(local.get("push"), dict) else {}
                sendkey = str(push.get("sendkey") or "").strip()
                if not sendkey:
                    self._json({"ok": False, "error": "未配置 SendKey，请先在配置页填写"})
                    return
                channels = ctx.channels()
                title, desp = build_push_content(channels, ctx.state())
                ok, message = send_serverchan(sendkey, title, desp)
                self._json({"ok": ok, "message": message})
            elif path == "/api/lan/enable":
                if not self._local_only():
                    return
                rt.enable_lan()
                self._json(rt.lan_status())
            elif path == "/api/lan/select":
                if not self._local_only():
                    return
                if not rt.lan_enabled:
                    self._json({"ok": False, "error": "手机访问未开启"}, 400)
                    return
                ip = str(data.get("ip") or "").strip()
                if not rt.select_lan_ip(ip):
                    self._json({"ok": False, "error": "IP 不在候选列表中"}, 400)
                    return
                self._json(rt.lan_status())
            elif path == "/api/lan/disable":
                if not self._local_only():
                    return
                rt.disable_lan()
                self._json({"ok": True, "enabled": False})
            elif path == "/api/autostart":
                if not self._local_only():
                    return
                if bool(data.get("enabled")):
                    ok, message = autostart_enable(ctx.startup_dir, ctx.app_dir or None)
                else:
                    ok, message = autostart_disable(ctx.startup_dir)
                status = autostart_status(ctx.startup_dir)
                self._json({"ok": ok, "message": message,
                            "supported": status["supported"],
                            "enabled": status["enabled"]})
            elif path == "/api/exit":
                # 仅桌面本机模式可退出。前面已过 Host / 验证码 / CSRF 校验，这里再限定本机。
                if not self._local_only():
                    return
                # 只置位，由 _watch_rebind 看门狗线程调用 server.shutdown()；
                # 绝不在请求线程里直接 shutdown，避免 serve_forever 与请求互相等待死锁。
                rt.stop_requested = True
                self._json({"ok": True})
            else:
                self._json({"ok": False, "error": "接口不存在"}, 404)

    return LocalHandler


def _bind_server(host, port, handler):
    """绑定并激活 HTTP 服务。

    Windows 上 SO_REUSEADDR 语义与 POSIX 相反：允许重复绑定已被监听的
    地址:端口，端口占用检测与顺延会失效（两个实例同端口并存）。
    故 win32 下关掉 allow_reuse_address 并设 SO_EXCLUSIVEADDRUSE，
    让占用真报错；POSIX 保持原样（快速重启免 TIME_WAIT 卡端口）。
    """
    server = http.server.ThreadingHTTPServer(
        (host, port), handler, bind_and_activate=False)
    try:
        if sys.platform == "win32":
            server.allow_reuse_address = False
            exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive is not None:
                server.socket.setsockopt(
                    socket.SOL_SOCKET, exclusive, 1)
        server.server_bind()
        server.server_activate()
    except BaseException:
        server.server_close()
        raise
    return server


def create_server(ctx, preferred_port=None, host="127.0.0.1", strict=False):
    """绑定服务。桌面模式端口被占用就向后顺延；strict=True（NAS）则固定端口直接报错。"""
    start = ctx.port if preferred_port is None else preferred_port
    handler = _make_handler(ctx)
    if strict:
        try:
            server = _bind_server(host, start, handler)
            return server, server.server_address[1]
        except OSError as exc:
            raise RuntimeError("NAS 端口 %d 被占用，无法启动；请在 NAS 上释放该端口或调整"
                               " docker-compose.yml 里的端口映射（注意两边数字要一致）：%s"
                               % (start, exc))
    last_error = None
    for candidate in range(start, start + 50):
        try:
            server = _bind_server(host, candidate, handler)
            return server, server.server_address[1]
        except OSError as exc:
            last_error = exc
    raise RuntimeError("端口 %d~%d 都被占用，无法启动本地服务：%s" % (
        start, start + 49, last_error))


def _open_browser_later(url):
    try:
        webbrowser.open(url)
    except Exception:
        pass  # 无桌面环境时静默，服务本身仍可用


def _watch_rebind(server, runtime, host, stop_event):
    """看门狗线程：发现开关切换/停止意图就从另一线程 shutdown serve_forever。"""
    while not stop_event.is_set():
        if runtime.stop_requested or runtime.desired_host != host:
            try:
                server.shutdown()
            except Exception:
                pass
            return
        stop_event.wait(0.2)


def _push_scheduler(ctx, runtime, stop_event):
    """推送定时线程：每 20 秒检查一次是否到点，当天只推一次。"""
    while not stop_event.wait(20):
        try:
            push_tick(ctx, runtime)
        except Exception:
            pass  # 定时推送失败不影响巡检台主功能


def cmd_serve(args):
    nas = _nas_mode_enabled(args)
    data_dir = _resolve_data_dir(args)
    config_path, local_path, state_path = _serve_paths(args, nas, data_dir)
    admin = None
    if nas:
        target = data_dir or "."
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as exc:
            print("[NAS] 无法创建数据目录 %s：%s" % (target, exc), flush=True)
            return 2
        admin = AdminAuth(os.path.join(target, "admin.json"))

    ctx = ServeContext(config_path=config_path, local_path=local_path,
                       state_path=state_path, port=args.port,
                       nas_mode=nas, data_dir=data_dir, admin=admin,
                       app_dir=os.path.dirname(os.path.abspath(__file__)))
    runtime = ctx.runtime
    scheduler_stop = threading.Event()
    threading.Thread(target=_push_scheduler,
                     args=(ctx, runtime, scheduler_stop), daemon=True).start()
    if nas:
        # NAS 模式：固定 0.0.0.0:8766，不开浏览器，口令鉴权，定时推送照常
        if not admin.initialized():
            print("[NAS] 首次启动，一次性初始化码：%s" % admin.init_code, flush=True)
            print("[NAS] 打开 NAS 地址:http://<NAS-IP>:%d/ ，输入初始化码并设置管理员口令；"
                  "初始化码用完即失效，重启未设置会重新生成。" % NAS_PORT, flush=True)
        else:
            print("[NAS] 管理员口令已配置，访问 NAS 地址需登录。", flush=True)
        print("[NAS] 数据目录：%s（配置 / 状态 / 口令哈希都存这里，容器重建不丢）。"
              % (data_dir or "."), flush=True)
        try:
            server, port = create_server(ctx, preferred_port=NAS_PORT,
                                         host="0.0.0.0", strict=True)
            runtime.current_port = port
            print("[NAS] 巡检台已启动：http://<NAS 局域网 IP>:%d/ （Ctrl+C 停止）" % port,
                  flush=True)
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        except RuntimeError as exc:
            print("[NAS] 启动失败：%s" % exc, flush=True)
            return 2
        finally:
            runtime.stop_requested = True
            scheduler_stop.set()
        print("巡检台已停止。")
        return 0

    # ---- 桌面模式：以下逻辑完全保留，行为不变 ----
    host = "127.0.0.1"
    preferred = args.port
    opened = False
    try:
        while True:
            # 默认只绑 127.0.0.1；用户主动开启手机访问后才重绑到 0.0.0.0（同端口）
            server, port = create_server(ctx, preferred_port=preferred, host=host)
            runtime.current_port = port
            runtime.desired_host = host
            url = "http://127.0.0.1:%d/" % port
            if not opened:
                print("巡检台已启动：%s" % url)
                print("默认只在本机可访问；在页面点「手机访问」才开启局域网，按 Ctrl+C 停止。")
                if not args.no_browser:
                    threading.Timer(0.6, _open_browser_later, args=(url,)).start()
                opened = True
            else:
                print("已切换监听地址：%s:%d" % (host, port))

            stop_watch = threading.Event()
            watcher = threading.Thread(target=_watch_rebind,
                                       args=(server, runtime, host, stop_watch), daemon=True)
            watcher.start()
            try:
                server.serve_forever()
            finally:
                stop_watch.set()
                watcher.join(timeout=2)
                server.server_close()

            if runtime.stop_requested:
                break
            host = runtime.desired_host  # 由开关设置为 0.0.0.0 或 127.0.0.1
            preferred = port  # 尽量保持同一端口
    except KeyboardInterrupt:
        pass
    finally:
        runtime.stop_requested = True
        scheduler_stop.set()
    print("巡检台已停止。")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="quota_watch.py",
        description="免费 AI 额度巡检台：零依赖、真实同步为核心、不存密码、不绕验证。",
    )
    sub = parser.add_subparsers(dest="command")

    rp = sub.add_parser("report", help="生成巡检报告（默认命令，不联网）")
    rp.add_argument("--config", default=DEFAULT_CONFIG)
    rp.add_argument("--state", default=DEFAULT_STATE)
    rp.add_argument("--out-md", default=DEFAULT_MD)
    rp.add_argument("--out-html", default=DEFAULT_HTML)
    rp.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD，默认今天")
    rp.set_defaults(func=cmd_report)

    sp = sub.add_parser("sync", help="拉取真实余额并更新报告（需 config.local.json）")
    sp.add_argument("--config", default=DEFAULT_CONFIG)
    sp.add_argument("--local-config", default=DEFAULT_LOCAL_CONFIG)
    sp.add_argument("--state", default=DEFAULT_STATE)
    sp.add_argument("--out-md", default=DEFAULT_MD)
    sp.add_argument("--out-html", default=DEFAULT_HTML)
    sp.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD，默认今天")
    sp.set_defaults(func=cmd_sync)

    mp = sub.add_parser("mark", help="手动标记今日已领（补充说明用）")
    mp.add_argument("channel", nargs="?", help="渠道名（可用子串匹配）")
    mp.add_argument("--all", action="store_true", help="标记全部渠道")
    mp.add_argument("--config", default=DEFAULT_CONFIG)
    mp.add_argument("--state", default=DEFAULT_STATE)
    mp.add_argument("--date", default=None, help="指定日期 YYYY-MM-DD，默认今天")
    mp.set_defaults(func=cmd_mark)

    vp = sub.add_parser("serve", help="启动本地巡检台（浏览器版），只绑定 127.0.0.1")
    vp.add_argument("--config", default=DEFAULT_CONFIG)
    vp.add_argument("--local-config", default=DEFAULT_LOCAL_CONFIG)
    vp.add_argument("--state", default=DEFAULT_STATE)
    vp.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help="首选端口，被占用则向后顺延（默认 %d；NAS 模式固定 %d）"
                         % (DEFAULT_PORT, NAS_PORT))
    vp.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    vp.add_argument("--nas", action="store_true",
                    help="NAS 模式：监听 0.0.0.0:%d，管理员口令鉴权（也可用环境变量 "
                         "%s=1）" % (NAS_PORT, NAS_MODE_ENV))
    vp.add_argument("--data-dir", default="",
                    help="NAS 数据目录：config.local.json / state.json / admin.json 存这里"
                         "（也可用环境变量 %s）" % NAS_DATA_DIR_ENV)
    vp.set_defaults(func=cmd_serve)

    return parser


def main(argv=None):
    _ensure_std_streams()  # pythonw 无控制台时 stdout/stderr 可能为 None
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        # PyInstaller 打包的 exe 双击时没有子命令：默认进 serve 打开浏览器页面；
        # 源码 CLI（python quota_watch.py）无参数保持 report 不变。
        # serve 桌面模式默认会开浏览器（--no-browser 才不开），NAS 模式不开。
        default_cmd = "serve" if getattr(sys, "frozen", False) else "report"
        args = parser.parse_args([default_cmd])
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
