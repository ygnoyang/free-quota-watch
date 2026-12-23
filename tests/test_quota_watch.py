"""quota_watch 的 unittest 测试：四类适配器解析、同步失败降级、数据来源标注。

全程用模拟响应（mock quota_watch._open），不碰真实密钥与账号。
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime

# 让 python3 -m unittest 从仓库任意位置运行都能找到被测模块
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import quota_watch as qw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
D = date(2026, 12, 20)

SAMPLE_CHANNELS = [
    {
        "name": "魔搭 ModelScope", "adapter": "modelscope", "source": "api",
        "quota": "每日登录 200 魔粒", "reset_rule": "每日重置",
        "expiry": "以官方为准", "overage_policy": "未知",
        "claim_url": "https://www.modelscope.cn", "console_url": "https://www.modelscope.cn",
    },
    {
        "name": "Cloudflare Workers AI", "adapter": "cloudflare", "source": "api",
        "quota": "每天 10000 Neurons", "reset_rule": "每日重置",
        "expiry": "以官方为准", "overage_policy": "报错不扣费",
        "claim_url": "", "console_url": "https://dash.cloudflare.com",
    },
]


class FakeResponse:
    """最小 urllib 响应替身：支持 read() / close()。"""

    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def close(self):
        pass


def make_urlopen(routes, record=None):
    """按 URL 子串路由到不同响应；异常对象会被抛出。

    routes: {"url 子串": payload 或 Exception}
    record: 可选列表，记录每个 (req, timeout) 以便断言请求头/请求体。
    """
    def fake(req, timeout=None):
        if record is not None:
            record.append((req, timeout))
        for key, value in routes.items():
            if key in req.full_url:
                if isinstance(value, Exception):
                    raise value
                return FakeResponse(value)
        raise AssertionError("unexpected URL: %s" % req.full_url)
    return fake


# --------------------------------------------------------------------------
# 原有基础能力
# --------------------------------------------------------------------------

class TestStateCrossDay(unittest.TestCase):
    def test_mark_and_claim_same_day(self):
        state = {}
        qw.mark_claimed(state, "魔搭 ModelScope", D)
        self.assertTrue(qw.is_claimed(state, "魔搭 ModelScope", D))

    def test_cross_day_reset(self):
        state = {}
        qw.mark_claimed(state, "魔搭 ModelScope", D)
        self.assertFalse(qw.is_claimed(state, "魔搭 ModelScope", date(2026, 12, 21)))

    def test_mark_twice_no_duplicate(self):
        state = {}
        qw.mark_claimed(state, "魔搭 ModelScope", D)
        qw.mark_claimed(state, "魔搭 ModelScope", D)
        self.assertEqual(state["claimed"]["魔搭 ModelScope"], ["2026-12-20"])

    def test_save_and_load_state(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "state.json")
            state = {}
            qw.mark_claimed(state, "魔搭 ModelScope", D)
            qw.save_state(state, path)
            loaded = qw.load_state(path)
            self.assertTrue(qw.is_claimed(loaded, "魔搭 ModelScope", D))
            self.assertFalse(qw.is_claimed(loaded, "魔搭 ModelScope", date(2026, 12, 21)))

    def test_load_missing_state(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(qw.load_state(os.path.join(td, "none.json")), {"claimed": {}})

    def test_single_string_date_compatible(self):
        state = {"claimed": {"魔搭 ModelScope": "2026-12-20"}}
        self.assertTrue(qw.is_claimed(state, "魔搭 ModelScope", D))
        qw.mark_claimed(state, "魔搭 ModelScope", date(2026, 12, 21))
        self.assertEqual(state["claimed"]["魔搭 ModelScope"],
                         ["2026-12-20", "2026-12-21"])

    def test_extra_fields_ignored(self):
        """sync 字段等多余字段不影响读取。"""
        state = {"version": 1, "claimed": {"魔搭 ModelScope": ["2026-12-20"]},
                 "sync": {"魔搭 ModelScope": {"ok": True}}}
        self.assertTrue(qw.is_claimed(state, "魔搭 ModelScope", D))


class TestRiskGrading(unittest.TestCase):
    def test_known_policies(self):
        self.assertEqual(qw.grade_risk("报错不扣费")[0], "低")
        self.assertEqual(qw.grade_risk("可能扣费")[0], "高")
        self.assertEqual(qw.grade_risk("未知")[0], "未知")

    def test_unknown_policy_defaults_to_unknown(self):
        self.assertEqual(qw.grade_risk("随便写的")[0], "未知")


# --------------------------------------------------------------------------
# 四类适配器解析（mock urllib）
# --------------------------------------------------------------------------

class TestNewApiAdapter(unittest.TestCase):
    def test_parse_success_and_headers(self):
        cfg = {"adapter": "newapi", "base": "https://newapi.example.com",
               "admin_token": "ADMIN", "new_api_user": "USER"}
        routes = {"https://newapi.example.com/api/channel/": {
            "success": True,
            "data": [{"id": 1, "name": "k1", "balance": 12.5, "used": 3.5}],
        }}
        record = []
        with patch("quota_watch._open",
                   side_effect=make_urlopen(routes, record)):
            result = qw.fetch_balance(cfg)
        self.assertTrue(result.ok)
        self.assertEqual(result.remaining, 12.5)
        self.assertEqual(result.used, 3.5)
        self.assertEqual(result.source, "newapi")
        self.assertTrue(result.synced_at)
        req = record[0][0]
        self.assertEqual(req.get_header("Authorization"), "Bearer ADMIN")
        self.assertEqual(req.get_header("New-api-user"), "USER")

    def test_defensive_field_names(self):
        cfg = {"adapter": "newapi", "base": "https://newapi.example.com",
               "admin_token": "T", "new_api_user": "U"}
        routes = {"https://newapi.example.com/api/channel/": {
            "data": [{"remain": "7.25", "consumed": 2}],
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertTrue(result.ok)
        self.assertEqual(result.remaining, 7.25)
        self.assertEqual(result.used, 2.0)

    def test_select_by_channel_id(self):
        cfg = {"adapter": "newapi", "base": "https://newapi.example.com",
               "admin_token": "T", "new_api_user": "U", "channel_id": 9}
        routes = {"https://newapi.example.com/api/channel/": {
            "data": [
                {"id": 1, "balance": 1},
                {"id": 9, "balance": 88, "used": 12},
            ],
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertEqual(result.remaining, 88)
        self.assertEqual(result.used, 12)

    def test_unparseable_fails_without_fabricating(self):
        cfg = {"adapter": "newapi", "base": "https://newapi.example.com",
               "admin_token": "T", "new_api_user": "U"}
        routes = {"https://newapi.example.com/api/channel/": {
            "data": [{"name": "k1", "type": 3}],
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIsNone(result.remaining)
        self.assertIn("余额/已用字段", result.error)

    def test_success_false_fails(self):
        cfg = {"adapter": "newapi", "base": "https://newapi.example.com",
               "admin_token": "T", "new_api_user": "U"}
        routes = {"https://newapi.example.com/api/channel/": {
            "success": False, "message": "token expired",
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIn("token expired", result.error)


class TestOpenAIAdapter(unittest.TestCase):
    def test_success_balance_formula(self):
        cfg = {"adapter": "openai", "base": "https://relay.example.com", "token": "T"}
        routes = {
            "/v1/dashboard/billing/subscription": {"hard_limit_usd": 10.0},
            "/v1/dashboard/billing/usage": {"total_usage": 1234.5},
        }
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertTrue(result.ok)
        self.assertAlmostEqual(result.used, 12.345)
        self.assertAlmostEqual(result.remaining, 10.0 - 12.345)
        self.assertEqual(result.unit, "USD")
        self.assertEqual(result.source, "openai")

    def test_missing_hard_limit_fails(self):
        cfg = {"adapter": "openai", "base": "https://relay.example.com"}
        routes = {
            "/v1/dashboard/billing/subscription": {"message": "no limit"},
            "/v1/dashboard/billing/usage": {"total_usage": 100},
        }
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIn("hard_limit_usd", result.error)

    def test_missing_total_usage_fails(self):
        cfg = {"adapter": "openai", "base": "https://relay.example.com"}
        routes = {
            "/v1/dashboard/billing/subscription": {"hard_limit_usd": 5},
            "/v1/dashboard/billing/usage": {},
        }
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIn("total_usage", result.error)


class TestCloudflareAdapter(unittest.TestCase):
    PAYLOAD = {
        "data": {"viewer": {"accounts": [{
            "aiInferenceAdaptiveGroups": [{"sum": {"totalNeurons": 250.5}}]
        }]}}
    }

    def test_success_remaining_is_10000_minus_used(self):
        cfg = {"adapter": "cloudflare", "account_id": "ACC", "token": "TOKEN"}
        routes = {"https://api.cloudflare.com/client/v4/graphql": self.PAYLOAD}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertTrue(result.ok)
        self.assertAlmostEqual(result.used, 250.5)
        self.assertAlmostEqual(result.remaining, 10000 - 250.5)
        self.assertEqual(result.unit, "Neurons")
        self.assertEqual(result.source, "cloudflare")

    def test_query_has_account_and_utc_date(self):
        cfg = {"adapter": "cloudflare", "account_id": "ACC123", "token": "TOKEN"}
        routes = {"https://api.cloudflare.com/client/v4/graphql": self.PAYLOAD}
        record = []
        with patch("quota_watch._open",
                   side_effect=make_urlopen(routes, record)):
            qw.fetch_balance(cfg)
        req = record[0][0]
        self.assertEqual(req.get_method(), "POST")
        sent = json.loads(req.data.decode("utf-8"))
        self.assertIn("ACC123", sent["query"])
        self.assertIn("aiInferenceAdaptiveGroups", sent["query"])
        self.assertIn("totalNeurons", sent["query"])

    def test_empty_groups_means_zero_used(self):
        cfg = {"adapter": "cloudflare", "account_id": "ACC", "token": "TOKEN"}
        routes = {"https://api.cloudflare.com/client/v4/graphql": {
            "data": {"viewer": {"accounts": [{"aiInferenceAdaptiveGroups": []}]}}
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertTrue(result.ok)
        self.assertEqual(result.used, 0.0)
        self.assertEqual(result.remaining, 10000.0)

    def test_graphql_errors_fail(self):
        cfg = {"adapter": "cloudflare", "account_id": "ACC", "token": "TOKEN"}
        routes = {"https://api.cloudflare.com/client/v4/graphql": {
            "errors": [{"message": "unauthorized"}],
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIn("unauthorized", result.error)


class TestModelScopeAdapter(unittest.TestCase):
    def test_success(self):
        cfg = {"adapter": "modelscope", "token": "MS_TOKEN"}
        routes = {"https://www.modelscope.cn/openapi/v1/magicubes/balance": {
            "data": {"available_balance": 88.5},
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertTrue(result.ok)
        self.assertEqual(result.remaining, 88.5)
        self.assertEqual(result.unit, "魔粒")
        self.assertEqual(result.source, "modelscope")

    def test_missing_available_balance_fails(self):
        cfg = {"adapter": "modelscope", "token": "MS_TOKEN"}
        routes = {"https://www.modelscope.cn/openapi/v1/magicubes/balance": {
            "data": {},
        }}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIn("available_balance", result.error)


class TestFetchBalanceErrors(unittest.TestCase):
    def test_missing_token_is_unconfigured(self):
        result = qw.fetch_balance({"adapter": "modelscope"})
        self.assertFalse(result.ok)
        self.assertTrue(qw._is_unconfigured(result))
        self.assertIsNone(result.remaining)

    def test_placeholder_token_is_unconfigured(self):
        result = qw.fetch_balance({"adapter": "modelscope", "token": "REPLACE_ME"})
        self.assertFalse(result.ok)
        self.assertTrue(qw._is_unconfigured(result))

    def test_unknown_adapter(self):
        result = qw.fetch_balance({"adapter": "whatever"})
        self.assertFalse(result.ok)
        self.assertIn("未知适配器", result.error)

    def test_no_adapter(self):
        result = qw.fetch_balance({"name": "x"})
        self.assertFalse(result.ok)
        self.assertIn("未配置适配器", result.error)

    def test_http_error_degrades(self):
        cfg = {"adapter": "modelscope", "token": "MS_TOKEN"}
        url = "https://www.modelscope.cn/openapi/v1/magicubes/balance"
        routes = {url: urllib.error.HTTPError(url, 500, "server error", {}, None)}
        with patch("quota_watch._open", side_effect=make_urlopen(routes)):
            result = qw.fetch_balance(cfg)
        self.assertFalse(result.ok)
        self.assertIn("HTTP 500", result.error)
        self.assertIsNone(result.remaining)


# --------------------------------------------------------------------------
# 数据来源标注与降级
# --------------------------------------------------------------------------

class TestSourceLabeling(unittest.TestCase):
    def test_direct_by_default(self):
        self.assertEqual(qw.describe_source({"name": "x", "source": "direct"}, {}, D)[0],
                         qw.SOURCE_DIRECT)

    def test_estimate_by_config(self):
        self.assertEqual(qw.describe_source({"name": "y", "source": "estimate"}, {}, D)[0],
                         qw.SOURCE_ESTIMATE)

    def test_manual_mark_becomes_estimate(self):
        state = {"claimed": {"x": ["2026-12-20"]}}
        self.assertEqual(qw.describe_source({"name": "x", "source": "direct"}, state, D)[0],
                         qw.SOURCE_ESTIMATE)

    def test_success_sync_label_and_time(self):
        state = {"sync": {"x": {
            "ok": True, "remaining": 5, "unit": "U",
            "synced_at": "2026-12-20T10:00:00+08:00", "source": "newapi",
        }}}
        label, rem, synced_at, error, failed = qw.describe_source(
            {"name": "x", "source": "api"}, state, D)
        self.assertEqual(label, qw.SOURCE_API)
        self.assertEqual(rem, "5 U")
        self.assertEqual(synced_at, "2026-12-20T10:00:00+08:00")
        self.assertFalse(failed)

    def test_failed_sync_degrades_and_shows_error(self):
        state = {"sync": {"x": {
            "ok": False, "error": "HTTP 500", "remaining": None,
        }}}
        label, rem, synced_at, error, failed = qw.describe_source(
            {"name": "x", "source": "api"}, state, D)
        self.assertEqual(label, qw.SOURCE_DIRECT)
        self.assertTrue(failed)
        self.assertEqual(error, "HTTP 500")
        self.assertEqual(rem, "—")

    def test_unconfigured_sync_degrades_without_error_banner(self):
        state = {"sync": {"x": {"ok": False, "error": "未配置魔搭访问令牌"}}}
        label, rem, synced_at, error, failed = qw.describe_source(
            {"name": "x", "source": "api"}, state, D)
        self.assertEqual(label, qw.SOURCE_DIRECT)
        self.assertFalse(failed)


class TestReportWithSyncData(unittest.TestCase):
    def test_markdown_shows_real_remaining_and_time(self):
        channel = {"name": "魔搭", "source": "api", "overage_policy": "未知"}
        state = {"sync": {"魔搭": {
            "ok": True, "remaining": 88.5, "unit": "魔粒",
            "synced_at": "2026-12-20T10:00:00+08:00", "source": "modelscope",
        }}}
        md = qw.render_markdown([channel], state, D)
        self.assertIn(qw.SOURCE_API, md)
        self.assertIn("88.5 魔粒", md)
        self.assertIn("2026-12-20T10:00:00+08:00", md)

    def test_markdown_failed_sync_not_fake_success(self):
        channel = {"name": "魔搭", "source": "api", "overage_policy": "未知"}
        state = {"sync": {"魔搭": {"ok": False, "error": "HTTP 500", "remaining": None}}}
        md = qw.render_markdown([channel], state, D)
        self.assertIn("同步失败", md)
        self.assertNotIn("- 数据来源：**%s**" % qw.SOURCE_API, md)
        self.assertIn("未实测（不编数字）", md)

    def test_html_escapes_and_source_badges(self):
        evil = [dict(SAMPLE_CHANNELS[0], name="<script>alert(1)</script>")]
        out = qw.render_html(evil, {}, D)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        self.assertIn('href="https://www.modelscope.cn"', out)
        self.assertIn("source-api", out)
        self.assertIn("仅直达", out)

    def test_html_is_mobile_first(self):
        out = qw.render_html(SAMPLE_CHANNELS, {}, D)
        self.assertIn('name="viewport" content="width=device-width', out)
        self.assertIn("font-size:16px", out)
        self.assertIn("min-height:48px", out)
        self.assertIn('class="btn" href="https://www.modelscope.cn"', out)
        self.assertNotIn("<table>", out)
        self.assertIn('class="card"', out)


# --------------------------------------------------------------------------
# sync 子命令：无密钥可生成报告、密钥不泄漏
# --------------------------------------------------------------------------

class TestSyncCommand(unittest.TestCase):
    def test_no_keys_still_generates_report_and_warns(self):
        with tempfile.TemporaryDirectory() as td:
            config = os.path.join(td, "config.json")
            with open(config, "w", encoding="utf-8") as f:
                json.dump({"channels": [SAMPLE_CHANNELS[0]]}, f)
            state_path = os.path.join(td, "state.json")
            md_path = os.path.join(td, "report.md")
            html_path = os.path.join(td, "report.html")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = qw.main(["sync", "--config", config,
                              "--local-config", os.path.join(td, "missing.json"),
                              "--state", state_path, "--out-md", md_path,
                              "--out-html", html_path, "--date", "2026-12-20"])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.exists(md_path))
            self.assertTrue(os.path.exists(html_path))
            self.assertIn("未配置", err.getvalue())
            with open(md_path, encoding="utf-8") as f:
                self.assertIn(qw.SOURCE_DIRECT, f.read())

    def test_sync_success_updates_report_and_hides_secrets(self):
        with tempfile.TemporaryDirectory() as td:
            config = os.path.join(td, "config.json")
            with open(config, "w", encoding="utf-8") as f:
                json.dump({"channels": [SAMPLE_CHANNELS[0]]}, f)
            local = os.path.join(td, "config.local.json")
            with open(local, "w", encoding="utf-8") as f:
                json.dump({"channels": {"魔搭 ModelScope": {"token": "SECRET123"}}}, f)
            state_path = os.path.join(td, "state.json")
            md_path = os.path.join(td, "report.md")
            html_path = os.path.join(td, "report.html")
            routes = {"https://www.modelscope.cn/openapi/v1/magicubes/balance": {
                "data": {"available_balance": 66.6},
            }}
            with patch("quota_watch._open", side_effect=make_urlopen(routes)):
                rc = qw.main(["sync", "--config", config, "--local-config", local,
                              "--state", state_path, "--out-md", md_path,
                              "--out-html", html_path, "--date", "2026-12-20"])
            self.assertEqual(rc, 0)
            with open(md_path, encoding="utf-8") as f:
                report = f.read()
            with open(state_path, encoding="utf-8") as f:
                state_text = f.read()
            self.assertIn(qw.SOURCE_API, report)
            self.assertIn("66.6 魔粒", report)
            self.assertNotIn("SECRET123", report)
            self.assertNotIn("SECRET123", state_text)

    def test_sync_failure_does_not_fake_success(self):
        with tempfile.TemporaryDirectory() as td:
            config = os.path.join(td, "config.json")
            with open(config, "w", encoding="utf-8") as f:
                json.dump({"channels": [SAMPLE_CHANNELS[1]]}, f)
            local = os.path.join(td, "config.local.json")
            with open(local, "w", encoding="utf-8") as f:
                json.dump({"channels": {"Cloudflare Workers AI": {
                    "account_id": "ACC", "token": "T",
                }}}, f)
            state_path = os.path.join(td, "state.json")
            md_path = os.path.join(td, "report.md")
            html_path = os.path.join(td, "report.html")
            url = "https://api.cloudflare.com/client/v4/graphql"
            routes = {url: urllib.error.HTTPError(url, 403, "forbidden", {}, None)}
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                with patch("quota_watch._open",
                           side_effect=make_urlopen(routes)):
                    rc = qw.main(["sync", "--config", config, "--local-config", local,
                                  "--state", state_path, "--out-md", md_path,
                                  "--out-html", html_path, "--date", "2026-12-20"])
            self.assertEqual(rc, 0)
            self.assertIn("同步失败", err.getvalue())
            with open(md_path, encoding="utf-8") as f:
                report = f.read()
            self.assertNotIn("- 数据来源：**%s**" % qw.SOURCE_API, report)
            self.assertIn("同步失败", report)
            self.assertIn("未实测（不编数字）", report)


class TestConfigShape(unittest.TestCase):
    def test_example_config_loads(self):
        channels = qw.load_config(os.path.join(ROOT, "config.example.json"))
        self.assertEqual(len(channels), 9)
        required = ("name", "source", "quota", "reset_rule", "expiry",
                    "overage_policy", "claim_url", "console_url")
        for channel in channels:
            for key in required:
                self.assertIn(key, channel)

    def test_example_demonstrates_four_adapters(self):
        with open(os.path.join(ROOT, "config.example.json"), encoding="utf-8") as f:
            data = json.load(f)
        demos = data["_适配器配置示例"]
        for key in ("newapi", "openai", "cloudflare", "modelscope"):
            self.assertEqual(demos[key]["adapter"], key)

    def test_end_to_end_report(self):
        with tempfile.TemporaryDirectory() as td:
            md_path = os.path.join(td, "r.md")
            html_path = os.path.join(td, "r.html")
            rc = qw.main(["report", "--config", os.path.join(ROOT, "config.example.json"),
                          "--state", os.path.join(td, "state.json"),
                          "--out-md", md_path, "--out-html", html_path,
                          "--date", "2026-12-20"])
            self.assertEqual(rc, 0)
            with open(md_path, encoding="utf-8") as f:
                self.assertIn("2026-12-20", f.read())
            with open(html_path, encoding="utf-8") as f:
                self.assertIn("<!DOCTYPE html>", f.read())


class TestNoRedirectAndLinkScheme(unittest.TestCase):
    def test_redirect_not_followed(self):
        # urllib 默认跳转会带上 Authorization；我们的处理器必须拒绝跳转
        handler = qw._NoRedirectHandler()
        req = qw.urllib.request.Request(
            "https://example.com/api", headers={"Authorization": "Bearer x"})
        result = handler.redirect_request(
            req, None, 302, "Found", {}, "https://evil.example/collect")
        self.assertIsNone(result)

    def test_javascript_link_dropped(self):
        channel = {"claim_url": "javascript:alert(1)",
                   "console_url": "https://example.com/console"}
        links = qw._links(channel)
        self.assertEqual(links, [("控制台", "https://example.com/console")])


# --------------------------------------------------------------------------
# 本地服务接口：标记 / 同步降级 / 配置不回显 / 只绑本机 / 跨站 POST 被拒
# --------------------------------------------------------------------------

LOCAL_ORIGIN = {"Origin": "http://127.0.0.1:8765"}
MS_TOKEN = "SUPERSECRET1234"
MS_URL = "https://www.modelscope.cn/openapi/v1/magicubes/balance"


def call_local(ctx, path, method="GET", body=None, headers=None):
    """不真正监听端口：直接驱动 handler，捕获状态码与响应体。"""
    Handler = qw._make_handler(ctx)
    h = Handler.__new__(Handler)
    h.path = path
    payload = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    # 真 HTTP 请求会带 Content-Length，假 handler 也要补上，否则 _body 读不到内容
    h.headers = dict(headers or {})
    h.headers.setdefault("Content-Length", str(len(payload)))
    h.headers.setdefault("Host", "127.0.0.1:8765")  # 真浏览器必带 Host
    h.rfile = io.BytesIO(payload)
    h.wfile = io.BytesIO()
    h.log_message = lambda *a, **k: None
    h.send_response = lambda code: setattr(h, "_status", code)
    h._hdrs = []
    h.send_header = lambda k, v: h._hdrs.append((k, v))
    h.end_headers = lambda: None
    if method == "POST":
        h.do_POST()
    else:
        h.do_GET()
    status = getattr(h, "_status", None)
    ctype = next((v for k, v in h._hdrs if k.lower() == "content-type"), "")
    if getattr(h, "return_headers", False):
        return status, h.wfile.getvalue().decode("utf-8"), ctype, h._hdrs
    return status, h.wfile.getvalue().decode("utf-8"), ctype


def call_local_full(ctx, path, method="GET", body=None, headers=None):
    """同 call_local，但额外返回响应头列表（用于断言 Set-Cookie）。"""
    Handler = qw._make_handler(ctx)
    h = Handler.__new__(Handler)
    h.path = path
    h.return_headers = True
    payload = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    h.headers = dict(headers or {})
    h.headers.setdefault("Content-Length", str(len(payload)))
    h.headers.setdefault("Host", "127.0.0.1:8765")
    h.rfile = io.BytesIO(payload)
    h.wfile = io.BytesIO()
    h.log_message = lambda *a, **k: None
    h.send_response = lambda code: setattr(h, "_status", code)
    h._hdrs = []
    h.send_header = lambda k, v: h._hdrs.append((k, v))
    h.end_headers = lambda: None
    if method == "POST":
        h.do_POST()
    else:
        h.do_GET()
    ctype = next((v for k, v in h._hdrs if k.lower() == "content-type"), "")
    return getattr(h, "_status", None), h.wfile.getvalue().decode("utf-8"), ctype, h._hdrs


def make_serve_ctx(td, channels=None, local=None):
    config_path = os.path.join(td, "config.json")
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump({"channels": channels if channels is not None else [SAMPLE_CHANNELS[0]]}, f)
    local_path = os.path.join(td, "config.local.json")
    if local is not None:
        with open(local_path, "w", encoding="utf-8") as f:
            json.dump(local, f)
    return qw.ServeContext(config_path=config_path, local_path=local_path,
                           state_path=os.path.join(td, "state.json"))


class TestLocalService(unittest.TestCase):
    def test_serve_subcommand_exists(self):
        args = qw.build_parser().parse_args(["serve"])
        self.assertEqual(args.command, "serve")
        self.assertFalse(args.no_browser)
        self.assertEqual(args.port, qw.DEFAULT_PORT)

    def test_server_binds_only_loopback(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            server, port = qw.create_server(ctx, preferred_port=0)
            try:
                self.assertEqual(server.server_address[0], "127.0.0.1")
                self.assertGreater(port, 0)
            finally:
                server.server_close()

    def test_port_fallback_when_occupied(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            first, port = qw.create_server(ctx, preferred_port=0)
            try:
                # 让首选端口确定被占用，服务必须顺延到另一个端口
                second, port2 = qw.create_server(ctx, preferred_port=port)
                try:
                    self.assertNotEqual(port2, port)
                finally:
                    second.server_close()
            finally:
                first.server_close()

    def test_homepage_has_actions_and_no_secret(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td, local={"channels": {
                "魔搭 ModelScope": {"token": MS_TOKEN}}})
            status, raw, ctype = call_local(ctx, "/")
            self.assertEqual(status, 200)
            self.assertIn("text/html", ctype)
            for text in ("标记已领", "同步余额", "刷新", "配置密钥"):
                self.assertIn(text, raw)
            self.assertNotIn(MS_TOKEN, raw)
            self.assertNotIn("尾号", raw)  # 首页不展示任何配置状态

    def test_config_page_and_api_never_echo_full_secret(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td, local={"channels": {
                "魔搭 ModelScope": {"token": MS_TOKEN}}})
            for path in ("/config", "/api/config"):
                status, raw, _ = call_local(ctx, path)
                self.assertEqual(status, 200)
                self.assertNotIn(MS_TOKEN, raw)
                self.assertIn("尾号 1234", raw)
                self.assertIn("在该平台控制台的 API 令牌/密钥页面创建", raw)

    def test_mark_and_unmark_endpoint(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/api/mark", "POST",
                                        {"channel": "魔搭 ModelScope",
                                         "claimed": True}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            state = qw.load_state(ctx.state_path)
            self.assertTrue(qw.is_claimed(state, "魔搭 ModelScope"))
            status, _, _ = call_local(ctx, "/api/mark", "POST",
                                      {"channel": "魔搭 ModelScope",
                                       "claimed": False}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            state = qw.load_state(ctx.state_path)
            self.assertFalse(qw.is_claimed(state, "魔搭 ModelScope"))

    def test_unknown_channel_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/api/mark", "POST",
                                        {"channel": "不存在的渠道"}, LOCAL_ORIGIN)
            self.assertEqual(status, 400)
            self.assertFalse(json.loads(raw)["ok"])

    def test_cross_site_post_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            for evil in ({"Origin": "https://evil.example"},
                         {"Referer": "https://evil.example/page"}):
                status, raw, _ = call_local(ctx, "/api/mark", "POST",
                                            {"channel": "魔搭 ModelScope"}, evil)
                self.assertEqual(status, 403)
                self.assertIn("跨站请求被拒绝", raw)
            # 没有任何来源头的浏览器 POST 同样拒绝；且没有写入状态
            status, _, _ = call_local(ctx, "/api/mark", "POST",
                                      {"channel": "魔搭 ModelScope"}, {})
            self.assertEqual(status, 403)
            self.assertFalse(os.path.exists(ctx.state_path))

    def test_localhost_referer_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, _, _ = call_local(ctx, "/api/mark", "POST",
                                      {"channel": "魔搭 ModelScope"},
                                      {"Referer": "http://localhost:8765/config"})
            self.assertEqual(status, 200)

    def test_sync_without_key_degrades_and_says_unconfigured(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)  # 没有 config.local.json
            status, raw, _ = call_local(ctx, "/api/sync", "POST", {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            data = json.loads(raw)
            self.assertEqual(data["summary"]["missing"], 1)
            self.assertEqual(data["summary"]["ok"], 0)
            ch = data["state"]["channels"][0]
            self.assertTrue(ch["unconfigured"])
            self.assertNotEqual(ch["source"], qw.SOURCE_API)
            _, page, _ = call_local(ctx, "/")
            self.assertIn("未配置密钥", page)  # 页面明确提示未配置，不假装成功
            with open(ctx.state_path, encoding="utf-8") as f:
                self.assertIn("未配置", f.read())

    def test_config_save_then_sync_uses_adapter_without_echo(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            new_token = "NEWTOKEN9999"
            status, raw, _ = call_local(ctx, "/api/config", "POST",
                                        {"channels": {"魔搭 ModelScope":
                                                      {"token": new_token}}}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertNotIn(new_token, raw)  # 保存接口不回显完整密钥
            with open(ctx.local_path, encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["channels"]["魔搭 ModelScope"]["token"], new_token)

            routes = {MS_URL: {"data": {"available_balance": 42.5}}}
            with patch("quota_watch._open", side_effect=make_urlopen(routes)):
                status, raw, _ = call_local(ctx, "/api/sync", "POST", {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            data = json.loads(raw)
            self.assertEqual(data["summary"]["ok"], 1)
            self.assertEqual(data["state"]["channels"][0]["source"], qw.SOURCE_API)
            self.assertEqual(data["state"]["channels"][0]["remaining"], "42.5 魔粒")
            self.assertNotIn(new_token, raw)
            with open(ctx.state_path, encoding="utf-8") as f:
                self.assertNotIn(new_token, f.read())
            # 保存后页面刷新也是尾号而非完整密钥
            _, page, _ = call_local(ctx, "/config")
            self.assertIn("尾号 9999", page)
            self.assertNotIn(new_token, page)

    def test_clear_config(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td, local={"channels": {
                "魔搭 ModelScope": {"token": MS_TOKEN}}})
            status, raw, _ = call_local(ctx, "/api/config/clear", "POST",
                                        {"channel": "魔搭 ModelScope"}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            with open(ctx.local_path, encoding="utf-8") as f:
                saved = json.load(f)
            self.assertNotIn("魔搭 ModelScope", saved["channels"])
            _, page, _ = call_local(ctx, "/config")
            self.assertNotIn("尾号 1234", page)

    def test_foreign_host_header_rejected(self):
        # 防 DNS 重绑定：Host 不是本机名一律拒绝
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, _, _ = call_local(ctx, "/", "GET", None,
                                      {"Host": "evil.example"})
            self.assertEqual(status, 403)
            status, _, _ = call_local(ctx, "/api/mark", "POST",
                                      {"channel": "魔搭 ModelScope"},
                                      dict(LOCAL_ORIGIN, Host="evil.example"))
            self.assertEqual(status, 403)
            self.assertFalse(os.path.exists(ctx.state_path))

    def test_static_mobile_report_endpoint_removed(self):
        """静态「手机报告」下载端点已删除，改为手机真同步 + 手机访问开关。"""
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/report.html")
            self.assertEqual(status, 404)
            _, page, _ = call_local(ctx, "/")
            self.assertNotIn("手机报告", page)
            self.assertIn("手机访问", page)

    def test_sync_scrubs_secret_from_error_text(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td, local={"channels": {
                "魔搭 ModelScope": {"token": MS_TOKEN}}})
            boom = Exception("request failed with token " + MS_TOKEN)
            routes = {MS_URL: boom}
            with patch("quota_watch._open", side_effect=make_urlopen(routes)):
                status, raw, _ = call_local(ctx, "/api/sync", "POST", {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertNotIn(MS_TOKEN, raw)
            with open(ctx.state_path, encoding="utf-8") as f:
                self.assertNotIn(MS_TOKEN, f.read())
            self.assertEqual(json.loads(raw)["summary"]["failed"], 1)


# --------------------------------------------------------------------------
# 退出接口权限：仅本机桌面可退 / 局域网手机禁退 / NAS 常开不可退
# --------------------------------------------------------------------------

class TestExitEndpoint(unittest.TestCase):
    def test_local_desktop_page_has_exit_button(self):
        page = qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=True)
        self.assertIn("退出巡检台", page)
        self.assertIn('id="btn-exit"', page)
        self.assertIn("/api/exit", page)

    def test_phone_page_has_no_exit_button(self):
        page = qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=False)
        self.assertNotIn("退出巡检台", page)
        self.assertNotIn('id="btn-exit"', page)

    def test_local_exit_succeeds_and_requests_stop(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            self.assertFalse(ctx.runtime.stop_requested)
            status, raw, _ = call_local(ctx, "/api/exit", "POST", {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            # 接口只置位，由看门狗线程真正 shutdown；下一用例验证置位会停服务
            self.assertTrue(ctx.runtime.stop_requested)

    def test_watchdog_shuts_server_down_when_exit_requested(self):
        calls = []
        rt = qw.RuntimeState()
        rt.stop_requested = True
        server = SimpleNamespace(shutdown=lambda: calls.append(1))
        qw._watch_rebind(server, rt, "127.0.0.1", threading.Event())
        self.assertEqual(calls, [1])  # 服务被停止，不是只改了个标志

    def test_lan_phone_exit_forbidden(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            phone_post = dict(LAN_ORIGIN, Cookie="qw_access=" + code)
            status, raw, _ = call_local(ctx, "/api/exit", "POST", {}, phone_post)
            self.assertEqual(status, 403)
            self.assertIn("只允许在本机", raw)
            self.assertFalse(json.loads(raw)["ok"])
            self.assertFalse(ctx.runtime.stop_requested)  # 手机端动不了本机服务

    def test_nas_mode_has_no_exit_button_and_exit_forbidden(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            ctx.admin.initialize(ctx.admin.init_code, "correct1")
            token = ctx.admin.login("correct1")
            status, raw, _ = call_local(ctx, "/", "GET", None, nas_headers(token))
            self.assertEqual(status, 200)
            self.assertNotIn("退出巡检台", raw)
            self.assertNotIn('id="btn-exit"', raw)
            self.assertNotIn("/api/exit", raw)
            self.assertIn("退出登录", raw)  # NAS 只有管理员「退出登录」
            # 即使管理员已登录，退出接口仍拒绝
            status, raw, _ = call_local(ctx, "/api/exit", "POST", {}, nas_headers(token))
            self.assertEqual(status, 403)
            self.assertFalse(json.loads(raw)["ok"])
            self.assertIn("NAS 常开模式不支持退出", raw)
            self.assertFalse(ctx.runtime.stop_requested)


class TestAutostartSwitch(unittest.TestCase):
    """开机自动启动开关：临时目录模拟启动文件夹，_write_lnk 打桩不真调 PowerShell。"""

    def _ctx(self, td):
        ctx = make_serve_ctx(td)
        ctx.startup_dir = os.path.join(td, "Startup")
        ctx.app_dir = td
        with open(os.path.join(td, qw.AUTOSTART_BAT_NAME), "w") as f:
            f.write("@echo off\r\n")
        return ctx

    def test_enable_disable_status_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx(td)
            lnk = os.path.join(ctx.startup_dir, qw.AUTOSTART_LNK_NAME)
            status, raw, _ = call_local(ctx, "/api/autostart/status", "GET", None, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["supported"])
            self.assertFalse(json.loads(raw)["enabled"])  # 默认关

            def fake_write(path, target, workdir, description=""):
                self.assertEqual(target, os.path.join(td, qw.AUTOSTART_BAT_NAME))
                self.assertEqual(workdir, td)
                with open(path, "w") as f:
                    f.write("lnk")

            with patch.object(qw, "_write_lnk", fake_write):
                status, raw, _ = call_local(ctx, "/api/autostart", "POST",
                                            {"enabled": True}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            self.assertTrue(json.loads(raw)["enabled"])
            self.assertTrue(os.path.isfile(lnk))

            status, raw, _ = call_local(ctx, "/api/autostart", "POST",
                                        {"enabled": False}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(raw)["enabled"])
            self.assertFalse(os.path.exists(lnk))

    def test_lan_phone_autostart_forbidden(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            ctx.startup_dir = os.path.join(td, "Startup")
            code = ctx.runtime.access_code
            phone = dict(LAN_ORIGIN, Cookie=qw.ACCESS_COOKIE + "=" + code)
            status, raw, _ = call_local(ctx, "/api/autostart", "POST",
                                        {"enabled": True}, phone)
            self.assertEqual(status, 403)
            self.assertFalse(os.path.exists(
                os.path.join(ctx.startup_dir, qw.AUTOSTART_LNK_NAME)))

    def test_config_page_switch_and_nas_no_switch(self):
        page = qw.render_config_html({}, [SAMPLE_CHANNELS[0]], is_local=True,
                                     autostart={"supported": True, "enabled": False,
                                                "message": ""})
        self.assertIn("开机自动启动", page)
        self.assertIn("未开启", page)
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            ctx.admin.initialize(ctx.admin.init_code, "correct1")
            token = ctx.admin.login("correct1")
            status, raw, _ = call_local(ctx, "/config", "GET", None, nas_headers(token))
            self.assertEqual(status, 200)
            self.assertNotIn('id="btn-autostart-on"', raw)


# --------------------------------------------------------------------------
# 二维码（零依赖本地生成）
# --------------------------------------------------------------------------

class TestQrCode(unittest.TestCase):
    URL = "http://192.168.1.50:8765/?code=a1b2c3d4e5f6a1b2c3d4e5f6"

    def test_structure_size_and_matrix(self):
        qr = qw.qr_encode(self.URL)
        self.assertEqual(qr["mode"], "byte")
        self.assertIn(qr["version"], range(1, 11))
        self.assertEqual(qr["size"], 21 + 4 * (qr["version"] - 1))
        self.assertEqual(len(qr["modules"]), qr["size"])
        self.assertTrue(all(len(row) == qr["size"] for row in qr["modules"]))
        self.assertTrue(any(any(row) for row in qr["modules"]))

    def test_three_finder_patterns(self):
        qr = qw.qr_encode(self.URL)
        m, n = qr["modules"], qr["size"]
        # 左上角 7x7：外圈深、内圈浅、中心 3x3 深
        self.assertTrue(all(m[0][x] for x in range(7)))
        self.assertTrue(all(m[6][x] for x in range(7)))
        self.assertTrue(all(m[y][0] for y in range(7)))
        self.assertTrue(all(m[y][6] for y in range(7)))
        self.assertFalse(m[1][1])
        self.assertTrue(all(m[y][x] for y in range(2, 5) for x in range(2, 5)))
        # 另两个角定位图案的中心
        self.assertTrue(m[3][n - 4])
        self.assertTrue(m[n - 4][3])

    def test_url_encoded_in_byte_mode(self):
        qr = qw.qr_encode(self.URL)
        bits = qr["payload_bits"]
        self.assertTrue(bits.startswith("0100"))  # 字节模式
        count = int(bits[4:12], 2)
        self.assertEqual(count, len(self.URL.encode("utf-8")))
        payload = bits[12:12 + count * 8]
        decoded = bytes(int(payload[i:i + 8], 2) for i in range(0, len(payload), 8))
        self.assertEqual(decoded.decode("utf-8"), self.URL)

    def test_svg_embeds_qr_without_external_resources(self):
        svg = qw.qr_svg(self.URL)
        self.assertIn("<svg", svg)
        self.assertIn("<path", svg)
        self.assertIn("shape-rendering", svg)
        self.assertNotIn("http://", svg.replace("http://www.w3.org/2000/svg", ""))
        self.assertNotIn("<script", svg)

    def test_long_url_raises(self):
        with self.assertRaises(ValueError):
            qw.qr_encode("x" * 500)


# --------------------------------------------------------------------------
# 二维码第二轮修复：格式/版本区域先占位再放数据（zxing 全解不出的根因）
# --------------------------------------------------------------------------

def _qr_extract_data_bits(modules, func, mask, n):
    """按之字形顺序从最终矩阵逆抽数据位并逆掩码，独立验证数据未被覆盖。"""
    bits = []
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
                    bits.append("1" if (modules[y][x] ^ qw._qr_mask_fn(mask, x, y)) else "0")
        right -= 2
    return "".join(bits)


def _qr_expected_all_bits(text, ec, ver):
    bits = qw._qr_payload_bits(text, ver)
    cap = qw._qr_capacity_data_codewords(ver, ec)
    words = qw._qr_make_codewords(bits, cap)
    return "".join(format(w, "08b") for w in qw._qr_interleave(words, ec, ver))


def _qr_expected_version_bits(ver):
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    return (ver << 12) | rem


class TestQrFormatVersionReservation(unittest.TestCase):
    """格式/版本区域必须在数据放置前标记 func，真实位写回后数据完整。"""

    SHORT = "http://192.168.1.50:8765/?code=a1b2c3d4e5f6a1b2c3d4e5f6"
    MEDIUM = "https://example.com/path?token=abcdef1234567890&x=" + "a" * 40
    LONG = "a" * 110          # 强制版本 7（含版本信息区域）
    V10 = "x" * 200           # 强制版本 10（计数位宽 16）

    def test_format_and_version_reserved_and_skipped_by_data_placement(self):
        """数据放置时格式/版本区域 func=True 且 visits=0（第二根因直接断言）。"""
        captured = []
        real_place = qw._qr_place_data

        def spy(modules, func, all_bits, mask, n):
            func_snapshot = [row[:] for row in func]
            result_modules, visits = real_place(modules, func, all_bits, mask, n)
            captured.append((func_snapshot, visits, n))
            return result_modules, visits

        with patch.object(qw, "_qr_place_data", side_effect=spy):
            qw._qr_build(self.LONG, "M", 0)

        self.assertEqual(len(captured), 1)
        func, visits, n = captured[0]
        fmt_pos = qw._qr_format_positions(n)
        self.assertEqual(len(fmt_pos), 30)  # 15 位 × 两份副本
        for _, x, y in fmt_pos:
            self.assertTrue(func[y][x], "格式位 (%d,%d) 未预留" % (x, y))
            self.assertEqual(visits[y][x], 0, "数据写进了格式位 (%d,%d)" % (x, y))
        self.assertTrue(func[n - 8][8])           # 固定深色模块
        self.assertEqual(visits[n - 8][8], 0)
        self.assertGreaterEqual(qw._qr_select_version(self.LONG, "M"), 7)
        ver_pos = qw._qr_version_positions(n)
        self.assertEqual(len(ver_pos), 36)        # 18 位 × 两块
        for _, x, y in ver_pos:
            self.assertTrue(func[y][x], "版本位 (%d,%d) 未预留" % (x, y))
            self.assertEqual(visits[y][x], 0, "数据写进了版本位 (%d,%d)" % (x, y))

    def test_final_format_and_version_bits_match_spec(self):
        """短/中/长链接：最终矩阵的格式位、版本位、固定深色模块均正确。"""
        for text in (self.SHORT, self.MEDIUM, self.LONG):
            ver = qw._qr_select_version(text, "M")
            for mask in range(8):
                modules, _, _ = qw._qr_build(text, "M", mask)
                n = len(modules)
                fmt = qw._qr_format_bits("M", mask)
                for i, x, y in qw._qr_format_positions(n):
                    self.assertEqual(modules[y][x], bool((fmt >> i) & 1),
                                     "格式位 (%d,%d) mask=%d 不符" % (x, y, mask))
                self.assertTrue(modules[n - 8][8])
                if ver >= 7:
                    vbits = _qr_expected_version_bits(ver)
                    for i, x, y in qw._qr_version_positions(n):
                        self.assertEqual(modules[y][x], bool((vbits >> i) & 1),
                                         "版本位 (%d,%d) 不符" % (x, y))

    def test_data_bits_survive_placement_short_medium_long(self):
        """短/中/长+v10：从最终矩阵逆抽数据位与期望码字逐位一致（未被覆盖）。"""
        for text in (self.SHORT, self.MEDIUM, self.LONG, self.V10):
            ver = qw._qr_select_version(text, "M")
            expected = _qr_expected_all_bits(text, "M", ver)
            for mask in range(8):
                modules, func, ver = qw._qr_build(text, "M", mask)
                n = len(modules)
                got = _qr_extract_data_bits(modules, func, mask, n)
                self.assertEqual(got[:len(expected)], expected,
                                 "数据位被覆盖：len=%d mask=%d" % (len(text), mask))
                self.assertTrue(set(got[len(expected):]) <= {"0"})

    def test_first_round_fixes_preserved(self):
        """第一轮修复未回退：while 遍历含列 0、多块交错、计数位宽、静区 4、SVG256。"""
        # 计数位宽：v1-9 为 8，v10 为 16
        for v in range(1, 10):
            self.assertEqual(qw._qr_count_bits(v), 8)
        self.assertEqual(qw._qr_count_bits(10), 16)
        self.assertEqual(qw._qr_select_version(self.V10, "M"), 10)
        self.assertTrue(qw._qr_payload_bits(self.V10, 10).startswith(
            "0100" + format(200, "016b")))

        # while 列遍历：列 0 的数据模块确实被访问（visits>0）
        n = 21
        f = [[False] * n for _ in range(n)]
        m = [[False] * n for _ in range(n)]
        _, visits = qw._qr_place_data(m, f, "1" * 10000, 0, n)
        self.assertTrue(any(visits[y][0] > 0 for y in range(n)), "第 0 列未被遍历")

        # 多块交错：v7-M 4 块，交错顺序为各块同下标依次取
        words = list(range(124))
        inter = qw._qr_interleave(words, "M", 7)
        self.assertEqual(len(inter), qw._qr_total_codewords(7))
        self.assertEqual(inter[:4], [words[0], words[31], words[62], words[93]])

        # 静区 4 + SVG256
        svg = qw.qr_svg(self.SHORT)
        self.assertIn('width="256" height="256"', svg)
        self.assertIn('viewBox="0 0 41 41"', svg)  # v4: n=33, +2*4 静区
        self.assertIn('fill="#ffffff"', svg)


# --------------------------------------------------------------------------
# Server 酱推送：内容脱敏 / 无密钥降级 / 接口失败 / 定时
# --------------------------------------------------------------------------

PUSH_CHANNELS = [{
    "name": "魔搭 ModelScope", "source": "api", "overage_policy": "未知",
    "claim_url": "https://www.modelscope.cn", "console_url": "javascript:alert(1)",
}]
PUSH_STATE = {
    "claimed": {"魔搭 ModelScope": ["2026-12-20"]},
    "sync": {"魔搭 ModelScope": {"ok": True, "remaining": 12345.678,
                                 "unit": "魔粒", "synced_at": "2026-12-20T10:00:00+08:00"}},
}


class TestPushContent(unittest.TestCase):
    def test_only_date_counts_status_and_links(self):
        title, desp = qw.build_push_content(PUSH_CHANNELS, PUSH_STATE, date(2026, 12, 20))
        self.assertLessEqual(len(title), 32)
        self.assertIn("2026-12-20", desp)
        self.assertIn("1/1", desp)
        self.assertIn("魔搭 ModelScope：已领", desp)
        self.assertIn("https://www.modelscope.cn", desp)

    def test_no_balance_digits_no_secret_no_js(self):
        _, desp = qw.build_push_content(PUSH_CHANNELS, PUSH_STATE, date(2026, 12, 20))
        self.assertNotIn("12345", desp)
        self.assertNotIn("魔粒", desp)
        self.assertNotIn("10:00", desp)
        self.assertNotIn("javascript", desp)
        self.assertNotIn("SendKey", desp)

    def test_unclaimed_status_present(self):
        _, desp = qw.build_push_content(PUSH_CHANNELS, {}, date(2026, 12, 20))
        self.assertIn("魔搭 ModelScope：未领", desp)
        self.assertIn("0/1", desp)


class TestServerChanSend(unittest.TestCase):
    def test_no_sendkey_makes_no_request(self):
        called = []
        ok, msg = qw.send_serverchan("", "t", "d", opener=lambda *a: called.append(a))
        self.assertFalse(ok)
        self.assertIn("未配置 SendKey", msg)
        self.assertEqual(called, [])

    def test_success_request_shape(self):
        record = []

        def opener(req, timeout=None):
            record.append((req, timeout))
            return FakeResponse({"code": 0, "message": ""})

        ok, msg = qw.send_serverchan("FAKEKEY1234", "标题", "正文", opener=opener)
        self.assertTrue(ok)
        self.assertIn("成功", msg)
        req, timeout = record[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertIn("sctapi.ftqq.com/FAKEKEY1234.send", req.full_url)
        self.assertEqual(timeout, qw.HTTP_TIMEOUT)
        body = req.data.decode("utf-8")
        self.assertIn("title=%E6%A0%87%E9%A2%98", body)
        self.assertIn("desp=", body)

    def test_title_truncated_to_32(self):
        record = []

        def opener(req, timeout=None):
            record.append(req)
            return FakeResponse({"code": 0})

        qw.send_serverchan("K", "标" * 100, "d", opener=opener)
        body = record[0].data.decode("utf-8")
        self.assertIn("title=", body)
        self.assertNotIn(urllib.parse.quote("标" * 33), body)

    def test_interface_failure_degrades_without_key_echo(self):
        def opener(req, timeout=None):
            raise Exception("network down with FAKEKEY1234")

        ok, msg = qw.send_serverchan("FAKEKEY1234", "t", "d", opener=opener)
        self.assertFalse(ok)
        self.assertNotIn("FAKEKEY1234", msg)
        self.assertIn("推送失败", msg)

    def test_api_error_code_degrades(self):
        def opener(req, timeout=None):
            return FakeResponse({"code": 1, "message": "sendkey error"})

        ok, msg = qw.send_serverchan("FAKEKEY1234", "t", "d", opener=opener)
        self.assertFalse(ok)
        self.assertIn("sendkey error", msg)
        self.assertNotIn("FAKEKEY1234", msg)


class TestPushConfigAndEndpoints(unittest.TestCase):
    def test_push_view_only_tail(self):
        local = {"push": {"sendkey": "SUPERSECRET1234", "enabled": True, "time": "09:00"}}
        view = qw.config_view(local)["push"]
        self.assertTrue(view["sendkey_configured"])
        self.assertEqual(view["sendkey_tail"], "1234")
        self.assertNotIn("SUPERSECRET", str(view))
        self.assertTrue(view["enabled"])
        self.assertEqual(view["time"], "09:00")

    def test_save_push_config_keep_empty_and_clear(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            qw.save_push_config(path, {"sendkey": "KEY1234", "enabled": True, "time": "09:00"})
            qw.save_push_config(path, {"sendkey": "", "time": "25:00"})  # 留空/非法不改
            local = qw.load_local_config(path)
            self.assertEqual(local["push"]["sendkey"], "KEY1234")
            self.assertEqual(local["push"]["time"], "09:00")
            qw.save_push_config(path, {"clear_sendkey": True})
            self.assertNotIn("sendkey", qw.load_local_config(path)["push"])

    def test_test_push_without_key(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/api/push/test", "POST", {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(raw)["ok"])
            self.assertIn("未配置 SendKey", raw)

    def test_push_now_content_no_balance(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            with open(ctx.local_path, "w", encoding="utf-8") as f:
                json.dump({"push": {"sendkey": "SUPERSECRET1234"}}, f)
            sent = []

            def fake_send(key, title, desp, opener=None):
                sent.append((key, title, desp))
                return True, "推送成功"

            with patch("quota_watch.send_serverchan", side_effect=fake_send):
                status, raw, _ = call_local(ctx, "/api/push/now", "POST", {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            self.assertNotIn("SUPERSECRET1234", raw)
            self.assertEqual(sent[0][0], "SUPERSECRET1234")
            self.assertNotIn("SUPERSECRET1234", sent[0][2])

    def test_push_config_endpoint_saves_and_hides(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/api/push/config", "POST",
                                        {"sendkey": "NEWKEY5678", "enabled": True,
                                         "time": "08:30"}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertNotIn("NEWKEY5678", raw)
            self.assertEqual(json.loads(raw)["config"]["push"]["sendkey_tail"], "5678")
            with open(ctx.local_path, encoding="utf-8") as f:
                saved = json.load(f)
            self.assertEqual(saved["push"]["sendkey"], "NEWKEY5678")
            self.assertEqual(saved["push"]["time"], "08:30")


class TestScheduledPush(unittest.TestCase):
    def test_should_push_now(self):
        cfg = {"enabled": True, "time": "09:00"}
        self.assertTrue(qw.should_push_now(cfg, datetime(2026, 12, 20, 9, 0), ""))
        self.assertFalse(qw.should_push_now(cfg, datetime(2026, 12, 20, 9, 1), ""))
        self.assertFalse(qw.should_push_now(cfg, datetime(2026, 12, 20, 9, 0), "2026-12-20"))
        self.assertFalse(qw.should_push_now({"enabled": False, "time": "09:00"},
                                            datetime(2026, 12, 20, 9, 0), ""))
        self.assertFalse(qw.should_push_now({"enabled": True, "time": "bad"},
                                            datetime(2026, 12, 20, 9, 0), ""))

    def _ctx_with_push(self, td, **push):
        ctx = make_serve_ctx(td)
        with open(ctx.local_path, "w", encoding="utf-8") as f:
            json.dump({"push": push}, f)
        return ctx

    def test_push_tick_once_per_day(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx_with_push(td, enabled=True, time="09:00", sendkey="K1234")
            rt = qw.RuntimeState()
            now = datetime(2026, 12, 20, 9, 0)
            with patch("quota_watch.send_serverchan", return_value=(True, "ok")) as send:
                self.assertEqual(qw.push_tick(ctx, rt, now), (True, "ok"))
                self.assertIsNone(qw.push_tick(ctx, rt, now))  # 当天不再推
                self.assertEqual(qw.push_tick(ctx, rt, datetime(2026, 12, 21, 9, 0)),
                                 (True, "ok"))
            self.assertEqual(send.call_count, 2)
            self.assertEqual(rt.last_push_date, "2026-12-21")

    def test_push_tick_no_key_marks_day_without_request(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = self._ctx_with_push(td, enabled=True, time="09:00")
            rt = qw.RuntimeState()
            with patch("quota_watch.send_serverchan") as send:
                ok, msg = qw.push_tick(ctx, rt, datetime(2026, 12, 20, 9, 0))
            self.assertFalse(ok)
            self.assertIn("未配置 SendKey", msg)
            send.assert_not_called()
            self.assertEqual(rt.last_push_date, "2026-12-20")


# --------------------------------------------------------------------------
# 手机真同步：默认关 / 验证码 / Cookie / 局域网隔离 / 关闭失效
# --------------------------------------------------------------------------

LAN_IP = "192.168.1.50"
LAN_HOST = LAN_IP + ":8765"
LAN_ORIGIN = {"Origin": "http://" + LAN_HOST, "Host": LAN_HOST}


def make_lan_ctx(td):
    """构造已开启手机访问的上下文，LAN IP 固定便于断言。"""
    ctx = make_serve_ctx(td)
    rt = ctx.runtime
    rt.allowed_hosts = set(qw.LOCAL_HOSTS) | {LAN_IP}
    rt.enable_lan()
    rt.current_port = 8765
    return ctx


class TestLanAccess(unittest.TestCase):
    def test_lan_default_off(self):
        rt = qw.RuntimeState()
        self.assertFalse(rt.lan_enabled)
        self.assertEqual(rt.access_code, "")
        self.assertEqual(rt.desired_host, "127.0.0.1")
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/api/lan/status", "GET", None, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(raw)["enabled"])

    def test_enable_generates_long_random_code_and_url(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            with patch("quota_watch.detect_lan_ip", return_value=LAN_IP):
                status, raw, _ = call_local(ctx, "/api/lan/enable", "POST", {}, LOCAL_ORIGIN)
            data = json.loads(raw)
            self.assertEqual(status, 200)
            self.assertTrue(data["enabled"])
            self.assertEqual(len(data["code"]), 8)
            self.assertIn("code=" + data["code"], data["url"])
            self.assertIn("<svg", data["svg"])
            self.assertEqual(ctx.runtime.desired_host, "0.0.0.0")

    def test_enable_requires_local(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            status, _, _ = call_local(ctx, "/api/lan/enable", "POST", {}, LAN_ORIGIN)
            self.assertEqual(status, 403)

    def test_select_lan_ip_changes_url_and_rejects_non_candidate(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            rt = ctx.runtime
            ips = ["10.0.0.5", LAN_IP]  # 注入两个候选，192.168 应被默认选中
            with patch("quota_watch._enum_local_ipv4", return_value=ips), \
                    patch("quota_watch.detect_lan_ip", return_value=LAN_IP):
                rt.enable_lan()
            rt.current_port = 8765
            first_url = rt.lan_url()
            self.assertEqual(rt.selected_lan_ip, LAN_IP)
            self.assertIn(LAN_IP, first_url)
            # 切到另一候选：状态、链接、二维码都随之变化
            status, raw, _ = call_local(ctx, "/api/lan/select", "POST",
                                        {"ip": "10.0.0.5"}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            data = json.loads(raw)
            self.assertTrue(data["ok"])
            self.assertEqual(data["selected_ip"], "10.0.0.5")
            self.assertEqual(data["lan_ip"], "10.0.0.5")
            self.assertIn("10.0.0.5", data["url"])
            self.assertNotEqual(data["url"], first_url)
            self.assertIn("<svg", data["svg"])
            # 非候选 IP 被拒，且不改变当前选择
            status, raw, _ = call_local(ctx, "/api/lan/select", "POST",
                                        {"ip": "8.8.8.8"}, LOCAL_ORIGIN)
            self.assertEqual(status, 400)
            self.assertFalse(json.loads(raw)["ok"])
            self.assertEqual(rt.selected_lan_ip, "10.0.0.5")

    def test_phone_without_code_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            status, raw, _ = call_local(ctx, "/", "GET", None, {"Host": LAN_HOST})
            self.assertEqual(status, 403)
            self.assertIn("验证码", raw)

    def test_phone_with_wrong_code_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            status, _, _ = call_local(ctx, "/?code=wrong", "GET", None, {"Host": LAN_HOST})
            self.assertEqual(status, 403)

    def test_phone_code_sets_httponly_cookie(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            status, raw, _, headers = call_local_full(
                ctx, "/?code=" + code, "GET", None, {"Host": LAN_HOST})
            self.assertEqual(status, 200)
            self.assertNotIn("/config", raw)
            cookies = [v for k, v in headers if k.lower() == "set-cookie"]
            self.assertEqual(len(cookies), 1)
            self.assertIn("HttpOnly", cookies[0])
            self.assertIn("qw_access=" + code, cookies[0])

    def test_phone_cookie_keeps_access_and_state_shared(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            phone = dict(LAN_ORIGIN, Cookie="qw_access=" + code)
            status, raw, _ = call_local(ctx, "/api/mark", "POST",
                                        {"channel": "魔搭 ModelScope", "claimed": True}, phone)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["state"]["channels"][0]["claimed"])
            # 电脑本机看到同样的状态（同一 state）
            _, local_state, _ = call_local(ctx, "/api/state", "GET", None, {})
            self.assertTrue(json.loads(local_state)["channels"][0]["claimed"])
            # 手机取消后本机也同步
            status, _, _ = call_local(ctx, "/api/mark", "POST",
                                      {"channel": "魔搭 ModelScope", "claimed": False}, phone)
            self.assertEqual(status, 200)
            _, local_state, _ = call_local(ctx, "/api/state", "GET", None, {})
            self.assertFalse(json.loads(local_state)["channels"][0]["claimed"])

    def test_disable_invalidates_code_and_cookie(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            ctx.runtime.disable_lan()
            self.assertEqual(ctx.runtime.access_code, "")
            self.assertEqual(ctx.runtime.desired_host, "127.0.0.1")
            status, _, _ = call_local(ctx, "/?code=" + code, "GET", None, {"Host": LAN_HOST})
            self.assertEqual(status, 403)
            status, _, _ = call_local(ctx, "/", "GET", None,
                                      {"Host": LAN_HOST, "Cookie": "qw_access=" + code})
            self.assertEqual(status, 403)

    def test_phone_forbidden_from_config_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            phone_get = {"Host": LAN_HOST, "Cookie": "qw_access=" + code}
            phone_post = dict(LAN_ORIGIN, Cookie="qw_access=" + code)
            for path in ("/config", "/api/config", "/api/lan/status"):
                status, _, _ = call_local(ctx, path, "GET", None, phone_get)
                self.assertEqual(status, 403, path)
            for path, body in (("/api/config", {"channels": {}}),
                               ("/api/config/clear", {"all": True}),
                               ("/api/push/config", {"enabled": True}),
                               ("/api/push/test", {}),
                               ("/api/lan/disable", {})):
                status, _, _ = call_local(ctx, path, "POST", body, phone_post)
                self.assertEqual(status, 403, path)

    def test_lan_mode_rejects_foreign_host_and_cross_site_post(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            # 防 DNS 重绑定：Host 不是本机名/本机局域网 IP
            status, _, _ = call_local(ctx, "/", "GET", None,
                                      {"Host": "evil.example", "Cookie": "qw_access=" + code})
            self.assertEqual(status, 403)
            # 跨站 POST：Origin 主机与 Host 不一致
            evil = {"Host": LAN_HOST, "Cookie": "qw_access=" + code,
                    "Origin": "http://evil.example", "Referer": "http://evil.example/x"}
            status, _, _ = call_local(ctx, "/api/mark", "POST",
                                      {"channel": "魔搭 ModelScope"}, evil)
            self.assertEqual(status, 403)

    def test_lan_mode_same_origin_post_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            phone = dict(LAN_ORIGIN, Cookie="qw_access=" + code)
            status, _, _ = call_local(ctx, "/api/sync", "POST", {}, phone)
            self.assertEqual(status, 200)

    def test_home_hides_config_entry_on_phone(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            _, raw, _ = call_local(ctx, "/?code=" + code, "GET", None, {"Host": LAN_HOST})
            self.assertNotIn("配置密钥", raw)
            self.assertNotIn("推送到微信", raw)
            self.assertIn("标记已领", raw)
            self.assertIn("同步余额", raw)


# --------------------------------------------------------------------------
# 局域网候选 IP 过滤与排序 / 8 位验证码字符集
# --------------------------------------------------------------------------

class TestLanCandidateIps(unittest.TestCase):
    def test_lan_ip_priority_excludes_virtual_and_loopback(self):
        # 198.18/19（TUN 基准测试网卡，正是踩坑的 198.18.0.1）、链路本地、
        # 回环、组播、保留、公网地址与非法串都不算局域网候选。
        for ip in ("198.18.0.1", "198.19.0.1", "198.19.255.254",
                   "169.254.1.1", "127.0.0.1", "127.255.255.1",
                   "224.0.0.1", "240.0.0.1", "0.1.2.3", "8.8.8.8",
                   "not-an-ip", "192.168.1.999"):
            self.assertIsNone(qw._lan_ip_priority(ip), ip)

    def test_candidate_ips_ranked_192_over_10_over_172(self):
        ips = ["172.16.5.4", "10.1.2.3", "192.168.1.9",
               "198.18.0.1", "169.254.7.7", "127.0.0.1",
               "192.168.1.2", "172.31.255.1"]
        with patch("quota_watch._enum_local_ipv4", return_value=ips):
            got = qw.candidate_lan_ips()
        self.assertEqual(got, ["192.168.1.2", "192.168.1.9", "10.1.2.3",
                               "172.16.5.4", "172.31.255.1"])

    def test_access_code_is_8_chars_without_confusables(self):
        # 字符集本身不含易混字符 I / O / 0 / 1
        self.assertFalse(set("IO01") & set(qw.ACCESS_CODE_CHARS))
        for _ in range(20):
            code = qw._new_access_code()
            self.assertEqual(len(code), 8)
            self.assertTrue(set(code) <= set(qw.ACCESS_CODE_CHARS))
            self.assertFalse(set("IO01") & set(code))


# --------------------------------------------------------------------------
# 第二轮：新手引导 / 配置页钥匙说明
# --------------------------------------------------------------------------

class TestOnboarding(unittest.TestCase):
    def test_onboarding_shows_on_local_first_visit(self):
        page = qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=True)
        for text in ("三步上手", "第 1 步", "第 2 步", "第 3 步", "跳过引导", "下一步"):
            self.assertIn(text, page)
        self.assertIn("不绑也能用", page)

    def test_onboarding_hidden_after_done(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "state.json")
            state = qw.mark_onboarding_done(path)
            self.assertTrue(state["onboarding_done"])
            self.assertTrue(qw.load_state(path)["onboarding_done"])
            page = qw.render_app_html(SAMPLE_CHANNELS, state, D, is_local=True)
            self.assertNotIn("三步上手", page)

    def test_onboarding_hidden_on_phone(self):
        page = qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=False)
        self.assertNotIn("三步上手", page)
        self.assertNotIn("data-onb", page)
        self.assertNotIn("跳过引导", page)

    def test_onboarding_endpoint_marks_done(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(ctx, "/api/onboarding/done", "POST",
                                        {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(raw)["ok"])
            self.assertTrue(qw.load_state(ctx.state_path)["onboarding_done"])
            _, page, _ = call_local(ctx, "/")
            self.assertNotIn("三步上手", page)

    def test_phone_forbidden_from_onboarding(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            phone_post = dict(LAN_ORIGIN, Cookie="qw_access=" + code)
            status, _, _ = call_local(ctx, "/api/onboarding/done", "POST",
                                      {}, phone_post)
            self.assertEqual(status, 403)
            self.assertFalse(qw.load_state(ctx.state_path).get("onboarding_done"))


class TestConfigKeyGuidance(unittest.TestCase):
    def test_each_target_has_purpose_and_no_bind(self):
        view = qw.config_view({})
        self.assertEqual(len(view["targets"]), 4)
        for t in view["targets"]:
            self.assertTrue(t["purpose"], t["name"])
            self.assertTrue(t["no_bind"], t["name"])
            for f in t["fields"]:
                self.assertTrue(f["help"])  # 去哪拿

    def test_config_page_shows_guidance(self):
        page = qw.render_config_html({}, [])
        for text in ("去哪拿", "绑了有啥用", "不绑的影响", "不绑也能用"):
            self.assertIn(text, page)

    def test_phone_config_page_has_no_channel_manager(self):
        page = qw.render_config_html({}, [], is_local=False)
        self.assertNotIn("渠道管理", page)
        self.assertNotIn("自己加一个渠道", page)
        self.assertNotIn("恢复默认预设", page)


# --------------------------------------------------------------------------
# 第二轮：预设渠道扩充 + 自加 / 删除 / 恢复默认
# --------------------------------------------------------------------------

class TestPresetChannels(unittest.TestCase):
    NEW = {
        "WorkBuddy / CodeBuddy 签到积分": "https://www.workbuddy.cn",
        "AtomCode CodingPlan 免费额度": "https://atomcode.atomgit.com",
        "七牛云 Conatus 免费 Token": "https://www.qiniu.com/ai/free-models/conatus-2026",
        "AMD Token Factory": "https://developer.amd.com.cn",
    }

    def test_four_new_presets_follow_research(self):
        channels = qw.load_config(os.path.join(ROOT, "config.example.json"))
        by_name = {c["name"]: c for c in channels}
        for name, url in self.NEW.items():
            self.assertIn(name, by_name)
            c = by_name[name]
            self.assertEqual(c["claim_url"], url)
            self.assertEqual(c["source"], "direct")  # 无公开余额接口，不混标
            self.assertFalse(c.get("adapter"))
            self.assertIn("以官方页面为准", c["notes"])

    def test_new_presets_do_not_fabricate_fixed_numbers(self):
        channels = qw.load_config(os.path.join(ROOT, "config.example.json"))
        by_name = {c["name"]: c for c in channels}
        self.assertIn("按账号而异", by_name["AMD Token Factory"]["quota"])
        self.assertIn("2026-12-31", by_name["七牛云 Conatus 免费 Token"]["expiry"])
        self.assertIn("每日 100", by_name["WorkBuddy / CodeBuddy 签到积分"]["quota"])
        self.assertNotIn("第 7 天 1000",
                         by_name["WorkBuddy / CodeBuddy 签到积分"]["reset_rule"])

    def test_new_presets_render_as_direct_only(self):
        channels = qw.load_config(os.path.join(ROOT, "config.example.json"))
        page = qw.render_app_html(channels, {}, D, is_local=True)
        self.assertIn("WorkBuddy / CodeBuddy 签到积分", page)
        self.assertIn("AMD Token Factory", page)
        self.assertIn("仅直达", page)
        self.assertIn("规则来源", page)


class TestCustomChannels(unittest.TestCase):
    BASE = [{"name": "魔搭 ModelScope", "source": "api",
             "claim_url": "https://www.modelscope.cn"}]

    def test_valid_channel_url(self):
        for value in ("", None, "http://a.com", "https://a.com/x"):
            self.assertTrue(qw.valid_channel_url(value), value)
        for value in ("javascript:alert(1)", "ftp://a.com", "//a.com", "a.com", "HTTPS://a.com"):
            self.assertFalse(qw.valid_channel_url(value), value)

    def test_add_channel_persists_without_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            local, err = qw.add_channel(
                self.BASE, path,
                {"name": "我的渠道", "claim_url": "https://a.com",
                 "reset_rule": "每日 00:00 重置", "notes": "规则来源：官方"})
            self.assertIsNone(err)
            saved = qw.load_local_config(path)
            names = [c["name"] for c in qw.web_channels(self.BASE, saved)]
            self.assertIn("我的渠道", names)
            self.assertEqual(len(names), 2)

    def test_add_channel_rejects_bad_url_and_empty_name(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            _, err = qw.add_channel(self.BASE, path,
                                    {"name": "坏链接", "claim_url": "javascript:alert(1)"})
            self.assertIn("http", err)
            self.assertFalse(os.path.exists(path))
            _, err = qw.add_channel(self.BASE, path, {"name": "   "})
            self.assertIn("名称", err)

    def test_add_channel_rejects_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            qw.add_channel(self.BASE, path, {"name": "我的渠道"})
            _, err = qw.add_channel(self.BASE, path, {"name": "我的渠道"})
            self.assertIn("同名", err)

    def test_delete_preset_hides_then_restore(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            qw.delete_channel(self.BASE, path, "魔搭 ModelScope")
            saved = qw.load_local_config(path)
            self.assertEqual(qw.web_channels(self.BASE, saved), [])
            qw.restore_default_channels(path)
            saved = qw.load_local_config(path)
            self.assertEqual([c["name"] for c in qw.web_channels(self.BASE, saved)],
                             ["魔搭 ModelScope"])

    def test_delete_custom_removes_it(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            qw.add_channel(self.BASE, path, {"name": "临时渠道"})
            qw.delete_channel(self.BASE, path, "临时渠道")
            saved = qw.load_local_config(path)
            self.assertEqual([c["name"] for c in qw.web_channels(self.BASE, saved)],
                             ["魔搭 ModelScope"])

    def test_custom_channel_can_override_preset(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            qw.add_channel(self.BASE, path,
                           {"name": "魔搭 ModelScope", "claim_url": "https://custom.example"})
            saved = qw.load_local_config(path)
            channels = qw.web_channels(self.BASE, saved)
            self.assertEqual(len(channels), 1)
            self.assertEqual(channels[0]["claim_url"], "https://custom.example")
            # 删掉覆盖层后预设自动回来
            qw.delete_channel(self.BASE, path, "魔搭 ModelScope")
            saved = qw.load_local_config(path)
            self.assertEqual(qw.web_channels(self.BASE, saved)[0]["claim_url"],
                             "https://www.modelscope.cn")

    def test_clear_all_keys_keeps_custom_channels(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "config.local.json")
            qw.add_channel(self.BASE, path, {"name": "我的渠道"})
            qw.save_web_config(path, {"New API（自建网关）": {"base": "https://x.example"}})
            qw.clear_web_config(path, clear_all=True)
            saved = qw.load_local_config(path)
            names = [c["name"] for c in qw.web_channels(self.BASE, saved)]
            self.assertIn("我的渠道", names)
            self.assertNotIn("New API（自建网关）", names)

    def test_channel_endpoints_add_delete_restore(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(
                ctx, "/api/channels/add", "POST",
                {"name": "接口加的", "claim_url": "https://a.com"}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertIn("接口加的", json.loads(raw)["channels"])
            status, raw, _ = call_local(
                ctx, "/api/channels/delete", "POST",
                {"name": "魔搭 ModelScope"}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertNotIn("魔搭 ModelScope", json.loads(raw)["channels"])
            status, raw, _ = call_local(ctx, "/api/channels/restore", "POST",
                                        {}, LOCAL_ORIGIN)
            self.assertEqual(status, 200)
            self.assertIn("魔搭 ModelScope", json.loads(raw)["channels"])

    def test_bad_channel_url_endpoint_returns_400(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_serve_ctx(td)
            status, raw, _ = call_local(
                ctx, "/api/channels/add", "POST",
                {"name": "坏", "claim_url": "javascript:alert(1)"}, LOCAL_ORIGIN)
            self.assertEqual(status, 400)
            self.assertFalse(json.loads(raw)["ok"])

    def test_phone_forbidden_from_channel_endpoints(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_lan_ctx(td)
            code = ctx.runtime.access_code
            phone_post = dict(LAN_ORIGIN, Cookie="qw_access=" + code)
            for path, body in (("/api/channels/add", {"name": "x"}),
                               ("/api/channels/delete", {"name": "魔搭 ModelScope"}),
                               ("/api/channels/restore", {})):
                status, _, _ = call_local(ctx, path, "POST", body, phone_post)
                self.assertEqual(status, 403, path)

    def test_config_page_shows_channel_manager(self):
        page = qw.render_config_html({}, self.BASE)
        for text in ("渠道管理", "当前渠道", "自己加一个渠道", "恢复默认预设", "魔搭 ModelScope"):
            self.assertIn(text, page)


class TestConfigConsoleDirect(unittest.TestCase):
    def test_config_page_has_console_direct_and_serverchan_links(self):
        chs = [
            {"name": "魔搭", "adapter": "modelscope",
             "console_url": "https://www.modelscope.cn"},
            {"name": "自加", "adapter": "manual",
             "claim_url": "https://example.com/console"},
        ]
        page = qw.render_config_html({}, chs)
        self.assertIn('href="https://www.modelscope.cn" target="_blank" rel="noopener"', page)
        self.assertIn('href="https://example.com/console" target="_blank" rel="noopener"', page)
        self.assertIn('href="https://sct.ftqq.com" target="_blank" rel="noopener"', page)
        self.assertGreaterEqual(page.count("控制台直达"), 2)

    def test_illegal_scheme_not_rendered(self):
        chs = [{"name": "坏", "adapter": "manual",
                "console_url": "javascript:alert(1)"}]
        page = qw.render_config_html({}, chs)
        self.assertNotIn("javascript:alert", page)
        self.assertEqual(qw._console_direct_button(chs[0]), "")


# --------------------------------------------------------------------------
# NAS 部署版：管理员口令鉴权 / 固定端口 / Host 校验 / 数据目录 / 部署文件
# --------------------------------------------------------------------------

NAS_HOST = "192.168.1.10:8766"
NAS_ORIGIN = {"Origin": "http://" + NAS_HOST, "Referer": "http://" + NAS_HOST + "/"}
NAS_COOKIE = "qw_admin"


def make_nas_ctx(td):
    ctx = make_serve_ctx(td)
    ctx.nas_mode = True
    ctx.data_dir = td
    ctx.port = qw.NAS_PORT
    ctx.runtime.current_port = qw.NAS_PORT
    ctx.admin = qw.AdminAuth(os.path.join(td, "admin.json"), fail_delay=0)
    return ctx


def nas_headers(token=None):
    h = dict(NAS_ORIGIN, Host=NAS_HOST)
    if token:
        h["Cookie"] = NAS_COOKIE + "=" + token
    return h


class TestNasMode(unittest.TestCase):
    def test_nas_flag_and_env_switch(self):
        args = qw.build_parser().parse_args(["serve", "--nas", "--data-dir", "/data"])
        self.assertTrue(args.nas)
        self.assertEqual(args.data_dir, "/data")
        self.assertTrue(qw._nas_mode_enabled(args))
        self.assertFalse(qw._nas_mode_enabled(qw.build_parser().parse_args(["serve"])))
        with patch.dict(os.environ, {"QUOTA_WATCH_NAS": "1"}):
            self.assertTrue(qw._nas_mode_enabled(None))
        with patch.dict(os.environ, {"QUOTA_WATCH_NAS": "0"}):
            self.assertFalse(qw._nas_mode_enabled(None))

    def test_nas_fixed_port_no_fallback(self):
        self.assertEqual(qw.NAS_PORT, 8766)
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            with patch.object(qw.http.server, "ThreadingHTTPServer",
                              side_effect=OSError("busy")):
                with self.assertRaises(RuntimeError) as cm:
                    qw.create_server(ctx, preferred_port=qw.NAS_PORT,
                                     host="0.0.0.0", strict=True)
            self.assertIn("8766", str(cm.exception))
            self.assertIn("占用", str(cm.exception))

    def test_data_dir_paths(self):
        args = SimpleNamespace(config="config.example.json",
                               local_config="config.local.json", state="state.json")
        cfg, local, state = qw._serve_paths(args, nas=True, data_dir="/data")
        self.assertEqual(cfg, "config.example.json")
        # 用 os.path.join 构造期望值：Windows 分隔符是反斜杠，
        # 写死 "/data/..." 在 windows-latest CI 上必挂（ntpath 实证）
        self.assertEqual(local, os.path.join("/data", "config.local.json"))
        self.assertEqual(state, os.path.join("/data", "state.json"))
        # 桌面模式完全不变
        self.assertEqual(qw._serve_paths(args, nas=False, data_dir=""),
                         ("config.example.json", "config.local.json", "state.json"))
        with patch.dict(os.environ, {"QUOTA_WATCH_DATA_DIR": "/volumes/usa"}):
            self.assertEqual(qw._resolve_data_dir(None), "/volumes/usa")

    def test_admin_password_hashed_not_plaintext(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "admin.json")
            admin = qw.AdminAuth(path, fail_delay=0)
            code = admin.init_code
            self.assertEqual(len(code), 12)
            self.assertFalse(admin.initialized())
            self.assertFalse(admin.login("supersecret"))
            self.assertTrue(admin.initialize(code, "supersecret"))
            self.assertTrue(admin.initialized())
            self.assertEqual(admin.init_code, "")
            with open(path, encoding="utf-8") as f:
                raw = f.read()
            self.assertNotIn("supersecret", raw)
            self.assertNotIn(code, raw)
            self.assertIn("pbkdf2_sha256", raw)
            self.assertEqual(len(admin.salt), 16)
            self.assertEqual(len(admin.hash_hex), 64)
            # 重启后：已初始化、初始化码不再生成、口令仍可登录
            reloaded = qw.AdminAuth(path, fail_delay=0)
            self.assertTrue(reloaded.initialized())
            self.assertEqual(reloaded.init_code, "")
            self.assertTrue(reloaded.login("supersecret"))

    def test_admin_session_and_logout(self):
        with tempfile.TemporaryDirectory() as td:
            admin = qw.AdminAuth(os.path.join(td, "a.json"), fail_delay=0)
            admin.initialize(admin.init_code, "correct1")
            self.assertFalse(admin.authorized("forged"))
            token = admin.login("correct1")
            self.assertTrue(token)
            self.assertTrue(admin.authorized(token))
            admin.logout(token)
            self.assertFalse(admin.authorized(token))
            expired = qw.AdminAuth(os.path.join(td, "b.json"), fail_delay=0)
            expired.initialize(expired.init_code, "correct1")
            tok = expired.login("correct1")
            expired.sessions[tok] = time.time() - 1
            self.assertFalse(expired.authorized(tok))

    def test_admin_login_rate_limited(self):
        with tempfile.TemporaryDirectory() as td:
            admin = qw.AdminAuth(os.path.join(td, "a.json"), fail_delay=0,
                                 max_failures=3, lock_seconds=60)
            admin.initialize(admin.init_code, "correct1")
            for _ in range(3):
                self.assertEqual(admin.login("badpass"), "")
            self.assertGreater(admin.locked_until, time.time())
            self.assertEqual(admin.login("correct1"), "")  # 锁定期内连正确口令也拒绝

    def test_host_allowlist_private_only(self):
        for host in ("192.168.1.10", "10.0.0.5", "172.16.3.4",
                     "localhost", "127.0.0.1", "nas.local"):
            self.assertTrue(qw._nas_host_name_allowed(host), host)
        for host in ("evil.example", "example.com", "8.8.8.8",
                     "192.168.1.10.evil.com", ""):
            self.assertFalse(qw._nas_host_name_allowed(host), host)

    def test_unlogged_only_sees_login_page(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            code = ctx.admin.init_code
            for path in ("/", "/config", "/api/config", "/api/state", "/api/nas/info"):
                status, raw, _ = call_local(ctx, path, "GET", None, {"Host": NAS_HOST})
                self.assertEqual(status, 200, path)
                self.assertIn("一次性初始化码", raw)
                self.assertNotIn("今日概览", raw)
                self.assertNotIn(code, raw)  # 初始化码只进日志，绝不回显到页面
            for path, body in (("/api/config", {"channels": {}}),
                               ("/api/mark", {"channel": "魔搭 ModelScope"}),
                               ("/api/nas/logout", {})):
                status, _, _ = call_local(ctx, path, "POST", body, nas_headers())
                self.assertEqual(status, 401, path)

    def test_init_code_flow_via_http(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            code = ctx.admin.init_code
            status, _, _ = call_local(ctx, "/api/nas/init", "POST",
                                      {"code": "WRONGCODE", "password": "goodpass1"},
                                      nas_headers())
            self.assertEqual(status, 403)
            status, _, _ = call_local(ctx, "/api/nas/init", "POST",
                                      {"code": code, "password": "123"}, nas_headers())
            self.assertEqual(status, 403)
            self.assertFalse(ctx.admin.initialized())
            status, _, _, headers = call_local_full(
                ctx, "/api/nas/init", "POST",
                {"code": code, "password": "goodpass1"}, nas_headers())
            self.assertEqual(status, 200)
            cookies = [v for k, v in headers if k.lower() == "set-cookie"]
            self.assertEqual(len(cookies), 1)
            self.assertIn(NAS_COOKIE + "=", cookies[0])
            self.assertIn("HttpOnly", cookies[0])
            self.assertIn("SameSite=Lax", cookies[0])
            self.assertIn("Max-Age=", cookies[0])
            self.assertEqual(ctx.admin.init_code, "")  # 用后失效
            status, _, _ = call_local(ctx, "/api/nas/init", "POST",
                                      {"code": code, "password": "goodpass1"}, nas_headers())
            self.assertEqual(status, 409)
            token = ctx.admin.login("goodpass1")
            status, raw, _ = call_local(ctx, "/", "GET", None, nas_headers(token))
            self.assertEqual(status, 200)
            self.assertIn("手机扫码", raw)
            self.assertIn("配置密钥", raw)

    def test_login_wrong_password_and_session(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            ctx.admin.initialize(ctx.admin.init_code, "correct1")
            status, _, _ = call_local(ctx, "/api/nas/login", "POST",
                                      {"password": "wrongpass"}, nas_headers())
            self.assertEqual(status, 403)
            status, _, _, headers = call_local_full(
                ctx, "/api/nas/login", "POST", {"password": "correct1"}, nas_headers())
            self.assertEqual(status, 200)
            cookie = [v for k, v in headers if k.lower() == "set-cookie"][0]
            token = cookie.split(";", 1)[0].split("=", 1)[1]
            self.assertTrue(ctx.admin.authorized(token))
            status, raw, _ = call_local(ctx, "/config", "GET", None, nas_headers(token))
            self.assertEqual(status, 200)
            self.assertIn("配置同步密钥", raw)
            status, raw, _ = call_local(ctx, "/config", "GET", None,
                                        nas_headers("forged"))
            self.assertNotIn("配置同步密钥", raw)
            status, _, _ = call_local(ctx, "/api/nas/logout", "POST", {},
                                      nas_headers(token))
            self.assertEqual(status, 200)
            self.assertFalse(ctx.admin.authorized(token))

    def test_nas_csrf_same_origin_required(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            ctx.admin.initialize(ctx.admin.init_code, "correct1")
            token = ctx.admin.login("correct1")
            body = {"channel": "魔搭 ModelScope"}
            no_origin = {"Host": NAS_HOST, "Cookie": NAS_COOKIE + "=" + token}
            status, _, _ = call_local(ctx, "/api/mark", "POST", body, no_origin)
            self.assertEqual(status, 403)
            evil = dict(no_origin, Origin="http://evil.example",
                        Referer="http://evil.example/")
            status, _, _ = call_local(ctx, "/api/mark", "POST", body, evil)
            self.assertEqual(status, 403)
            status, _, _ = call_local(ctx, "/api/mark", "POST", body, nas_headers(token))
            self.assertEqual(status, 200)

    def test_nas_host_rejects_public_domain(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            ctx.admin.initialize(ctx.admin.init_code, "correct1")
            token = ctx.admin.login("correct1")
            for host in ("evil.example", "public.example.com", "8.8.8.8"):
                hdr = {"Host": host + ":8766", "Cookie": NAS_COOKIE + "=" + token}
                status, _, _ = call_local(ctx, "/", "GET", None, hdr)
                self.assertEqual(status, 403, host)
            for host in ("127.0.0.1", "localhost", "10.0.0.5", "192.168.1.10"):
                hdr = {"Host": host + ":8766", "Cookie": NAS_COOKIE + "=" + token}
                status, _, _ = call_local(ctx, "/", "GET", None, hdr)
                self.assertEqual(status, 200, host)

    def test_nas_config_endpoint_after_login(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            ctx.admin.initialize(ctx.admin.init_code, "correct1")
            token = ctx.admin.login("correct1")
            secret = "sk-abcdefghijklmnop"
            status, raw, _ = call_local(
                ctx, "/api/config", "POST",
                {"channels": {"魔搭 ModelScope": {"token": secret}}}, nas_headers(token))
            self.assertEqual(status, 200)
            self.assertNotIn(secret, raw)
            self.assertIn("尾号 mnop", raw)
            with open(ctx.local_path, encoding="utf-8") as f:
                self.assertIn(secret, f.read())  # 只落数据目录，不回显

    def test_nas_qr_info_has_no_secret(self):
        with tempfile.TemporaryDirectory() as td:
            ctx = make_nas_ctx(td)
            code = ctx.admin.init_code
            ctx.admin.initialize(code, "correct1")
            token = ctx.admin.login("correct1")
            status, raw, _ = call_local(ctx, "/api/nas/info", "GET", None,
                                        nas_headers(token))
            self.assertEqual(status, 200)
            info = json.loads(raw)
            self.assertTrue(info["url"].startswith("http://"))
            self.assertIn(NAS_HOST, info["url"])
            self.assertTrue(info["svg"])
            self.assertNotIn(code, raw)
            self.assertNotIn("correct1", raw)


class TestNasDeploymentFiles(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as f:
            self.dockerfile = f.read()
        with open(os.path.join(ROOT, "docker-compose.yml"), encoding="utf-8") as f:
            self.compose = f.read()
        with open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8") as f:
            self.dockerignore = f.read()

    def test_dockerfile_key_fields(self):
        d = self.dockerfile
        self.assertIn("FROM python:", d)
        self.assertRegex(d, r"(?m)^USER\s+(?!root)")
        self.assertIn("HEALTHCHECK", d)
        self.assertIn("EXPOSE 8766", d)
        self.assertIn("--nas", d)
        self.assertIn("/data", d)
        self.assertNotIn("COPY team", d)
        self.assertNotIn("BRIEF.md", d)
        # 回归：源文件 600 权限时非 root 读不到 quota_watch.py，
        # 容器 Restarting (2) Permission denied（NAS 实测 2026-12-20）
        self.assertIn("COPY --chmod=644 quota_watch.py", d)

    def test_compose_key_fields(self):
        c = self.compose
        self.assertIn("build: .", c)
        self.assertIn("8766:8766", c)
        self.assertIn("./data:/data", c)
        self.assertIn("restart: unless-stopped", c)
        self.assertIn("TZ=Asia/Shanghai", c)
        self.assertIn("QUOTA_WATCH_NAS", c)
        self.assertIn("QUOTA_WATCH_DATA_DIR", c)

    def test_dockerignore_excludes_internal_files(self):
        d = self.dockerignore
        for token in ("team/", "BRIEF.md", "config.local.json", "state.json",
                      "report.md", "report.html", "__pycache__"):
            self.assertIn(token, d, token)

    def test_readme_nas_section_and_safety_boundary(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            r = f.read()
        for token in ("NAS", "8766", "初始化码", "飞牛", "群晖", "局域网",
                      "端口映射", "弱口令", "微信推送"):
            self.assertIn(token, r, token)


class TestAutostartAndReadmeFiles(unittest.TestCase):
    """自启脚本 / systemd 单元 / README 三档与 N1 文案存在性。"""

    def test_windows_autostart_bat_exists_utf8_crlf(self):
        path = os.path.join(ROOT, "NAS模式-开机自启.bat")
        self.assertTrue(os.path.isfile(path), "Windows 自启脚本缺失")
        with open(path, "rb") as f:
            raw = f.read()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"),
                         "bat 必须全为 CRLF 行尾，不许混入 LF")
        text = raw.decode("utf-8")  # UTF-8+CRLF，bat 内 chcp 65001（Win10/11）
        for token in ("--nas", "quota_watch.py", "start", "/min",
                      "shell:startup", "最小化"):
            self.assertIn(token, text, token)

    def test_systemd_unit_exists_and_key_fields(self):
        path = os.path.join(ROOT, "quota-watch.service")
        self.assertTrue(os.path.isfile(path), "systemd 单元文件缺失")
        with open(path, encoding="utf-8") as f:
            s = f.read()
        for token in ("[Unit]", "[Service]", "[Install]",
                      "WorkingDirectory=/opt/quota-watch", "ExecStart=",
                      "quota_watch.py serve --nas", "Restart=always",
                      "User=qwatch", "WantedBy=multi-user.target"):
            self.assertIn(token, s, token)

    def test_readme_three_tiers_and_positioning(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            r = f.read()
        for token in ("电脑版（普通人够用）", "NAS 版",
                      "闲置小主机 / 旧电脑常开版（体验完整）",
                      "手机扫码只是附带功能，微信推送才是手机主力"):
            self.assertIn(token, r, token)

    def test_exit_js_string_not_broken(self):
        # 回归：退出按钮 JS 字符串曾多一个引号，整页脚本语法错误，
        # 导致引导跳过/同步/手机访问全部失效（2026-12-20 实测）。
        page = qw.render_app_html(SAMPLE_CHANNELS, {}, today=D, is_local=True)
        self.assertNotIn("1rem\">'<h1>", page)
        self.assertIn("1rem\"><h1>已退出巡检台</h1>", page)

    @unittest.skipUnless(shutil.which("node"), "无 node，跳过 JS 语法检查")
    def test_all_page_scripts_parse(self):
        # 上面那次事故的类级防护：任一页面脚本有一个引号写错，
        # 整页按钮全死而其余测试照样全绿。把每个页面的 <script>
        # 抽出来真做语法检查（node --check），不再只盯出错那一行。
        pages = {
            "app-local": qw.render_app_html(
                SAMPLE_CHANNELS, {}, today=D, is_local=True),
            "app-phone": qw.render_app_html(
                SAMPLE_CHANNELS, {}, today=D, is_local=False),
            "app-nas": qw.render_app_html(
                SAMPLE_CHANNELS, {}, today=D, is_local=False, nas=True),
            "config": qw.render_config_html({}, SAMPLE_CHANNELS),
            "login-init": qw.render_login_html(True),
            "login": qw.render_login_html(False),
        }
        checked = 0
        for name, page in pages.items():
            for i, js in enumerate(
                    re.findall(r"<script>(.*?)</script>", page, re.S)):
                checked += 1
                with tempfile.NamedTemporaryFile(
                        "w", suffix=".js", encoding="utf-8",
                        delete=False) as f:
                    f.write(js)
                    path = f.name
                try:
                    r = subprocess.run(
                        ["node", "--check", path],
                        capture_output=True, text=True, timeout=30)
                finally:
                    os.unlink(path)
                self.assertEqual(
                    r.returncode, 0,
                    f"{name} 第{i}段脚本语法错误：{r.stderr[:400]}")
        self.assertGreaterEqual(checked, 5)

    def test_readme_n1_armbian_section(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            r = f.read()
        for token in ("斐讯 N1", "Armbian", "零依赖", "systemd",
                      "ARM64", "功耗", "不做公网端口映射"):
            self.assertIn(token, r, token)


# --------------------------------------------------------------------------
# 定版 v1.0.0：单一常量与页面/报告展示
# --------------------------------------------------------------------------

class TestVersion(unittest.TestCase):
    def test_version_constant(self):
        self.assertEqual(qw.VERSION, "1.0.0")

    def test_homepage_footers_show_version(self):
        tag = "v" + qw.VERSION
        for page in (
            qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=True),
            qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=False),
            qw.render_app_html(SAMPLE_CHANNELS, {}, D, is_local=False, nas=True),
            qw.render_login_html(True),
            qw.render_login_html(False),
        ):
            self.assertIn(tag, page)

    def test_report_markdown_and_html_show_version(self):
        tag = "v" + qw.VERSION
        self.assertIn(tag, qw.render_markdown(SAMPLE_CHANNELS, {}, D))
        self.assertIn(tag, qw.render_html(SAMPLE_CHANNELS, {}, D))

    def test_generated_report_files_show_version(self):
        tag = "v" + qw.VERSION
        with tempfile.TemporaryDirectory() as td:
            md_path = os.path.join(td, "report.md")
            html_path = os.path.join(td, "report.html")
            rc = qw.main(["report", "--config", os.path.join(ROOT, "config.example.json"),
                          "--state", os.path.join(td, "state.json"),
                          "--out-md", md_path, "--out-html", html_path,
                          "--date", "2026-12-20"])
            self.assertEqual(rc, 0)
            with open(md_path, encoding="utf-8") as f:
                self.assertIn(tag, f.read())
            with open(html_path, encoding="utf-8") as f:
                self.assertIn(tag, f.read())


class TestDefaultCommand(unittest.TestCase):
    """无子命令时的默认行为：exe（frozen）走 serve，源码 CLI 走 report。"""

    def _run_main(self, argv, frozen):
        # mock 掉两个子命令，绝不真的启动服务或生成报告
        with patch.object(qw.sys, "frozen", frozen, create=True), \
             patch.object(qw, "cmd_serve", return_value=0) as serve_mock, \
             patch.object(qw, "cmd_report", return_value=0) as report_mock:
            rc = qw.main(argv)
        return rc, serve_mock, report_mock

    def test_frozen_no_args_defaults_to_serve(self):
        rc, serve_mock, report_mock = self._run_main([], True)
        self.assertEqual(rc, 0)
        serve_mock.assert_called_once()
        report_mock.assert_not_called()
        # serve 桌面模式默认会打开浏览器（--no-browser 未设置）
        self.assertFalse(serve_mock.call_args.args[0].no_browser)

    def test_source_no_args_defaults_to_report(self):
        rc, serve_mock, report_mock = self._run_main([], False)
        self.assertEqual(rc, 0)
        report_mock.assert_called_once()
        serve_mock.assert_not_called()

    def test_frozen_explicit_command_is_kept(self):
        # 显式给出子命令时不能被 frozen 默认值覆盖
        rc, serve_mock, report_mock = self._run_main(
            ["report", "--date", "2026-12-20"], True)
        self.assertEqual(rc, 0)
        report_mock.assert_called_once()
        serve_mock.assert_not_called()

    def test_open_browser_helper_calls_webbrowser(self):
        # serve 桌面模式靠这个 helper 打开浏览器页面；确认它确实调用 webbrowser
        with patch.object(qw.webbrowser, "open") as browser_mock:
            qw._open_browser_later("http://127.0.0.1:8765/")
        browser_mock.assert_called_once_with("http://127.0.0.1:8765/")


class TestStdioEncoding(unittest.TestCase):
    """回归：Windows 英文环境/CI 的 cp1252 stdout 上中文 print 曾崩
    UnicodeEncodeError（GitHub Actions windows-latest 第 5 步实测）。"""

    def test_cp1252_stdout_reconfigured_to_utf8(self):
        buf_out, buf_err = io.BytesIO(), io.BytesIO()
        fake_out = io.TextIOWrapper(buf_out, encoding="cp1252")
        fake_err = io.TextIOWrapper(buf_err, encoding="cp1252")
        with patch.object(sys, "stdout", fake_out), \
             patch.object(sys, "stderr", fake_err):
            qw._ensure_std_streams()
            print("已生成报告")
            print("同步失败", file=sys.stderr)
            fake_out.flush()
            fake_err.flush()
        self.assertIn("已生成报告", buf_out.getvalue().decode("utf-8"))
        self.assertIn("同步失败", buf_err.getvalue().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
