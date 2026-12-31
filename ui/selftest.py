#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ui/model_config.py 的自检：只碰临时副本，不读也不写真实 .env。

覆盖：
1. build_state：识别平台/当前模型/推荐项，响应里绝不出现 Key；
2. apply_model：白名单拒绝、同模型拒绝、写入后除 TEXT_MODEL 外逐字节不变（含 CRLF 与被注释的旧行）、
   备份文件内容等于原文件、审计落行、可重复切换；
3. 非支持平台只读；没有 TEXT_MODEL 行时追加；
4. HTTP 端到端：无 token 403、错 Content-Type 415、非法模型 400、合法 200 且文件真变、shutdown 后线程退出。

运行：python ui/selftest.py
"""
from __future__ import annotations

import json
import secrets
import shutil
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import model_config as mc  # noqa: E402


SAMPLE = (
    "# 顶部说明行\r\n"
    "VISION_MODEL=glm-4v-flash\r\n"
    "TEXT_API_KEY=sk-test-secret-value\r\n"
    "TEXT_BASE_URL=https://open.bigmodel.cn/api/paas/v4/\r\n"
    "TEXT_MODEL=glm-4-flash\r\n"
    "# TEXT_MODEL=glm-9-commented\r\n"
    "TIMEOUT=120\r\n"
)


def run() -> None:
    root = mc.SKILL_ROOT / ".skill_backup" / f"selftest-{secrets.token_hex(4)}"
    root.mkdir(parents=True, exist_ok=True)
    try:
        env = root / ".env"
        env.write_bytes(SAMPLE.encode("utf-8"))

        # 1) state 与不泄露 Key
        st = mc.build_state(env)
        assert st["model"] == "glm-4-flash", st
        assert st["providerSupported"] and st["provider"]["id"] == "open.bigmodel.cn", st
        assert st["keySet"] is True and st["canApply"] is True, st
        assert len(st["presets"]) == 4, st["presets"]
        assert [p["model"] for p in st["presets"] if p["recommended"]] == ["glm-5.3-flash"]
        assert "sk-test-secret-value" not in json.dumps(st, ensure_ascii=False), "state 不得带 Key"

        # 2) 白名单与同值拒绝
        for bad, needle in (("deepseek-chat", "不在可选列表"), ("glm-4-flash", "不需要切换"), ("", "没有选模型")):
            try:
                mc.apply_model(env, bad)
                raise AssertionError(f"应拒绝 {bad!r}")
            except ValueError as exc:
                assert needle in str(exc), str(exc)
        assert env.read_bytes().decode("utf-8") == SAMPLE, "被拒时不得改文件"

        # 3) 正常切换：逐字节对比
        res = mc.apply_model(env, "glm-5.3-flash")
        assert res["ok"] and res["old"] == "glm-4-flash" and res["new"] == "glm-5.3-flash", res
        expected = SAMPLE.replace("TEXT_MODEL=glm-4-flash\r\n", "TEXT_MODEL=glm-5.3-flash\r\n")
        assert env.read_bytes().decode("utf-8") == expected, "除 TEXT_MODEL 行外必须逐字节不变（含 CRLF 与注释行）"
        bak = root / ".skill_backup" / "model-config" / res["backup"]
        assert bak.exists() and bak.read_bytes().decode("utf-8") == SAMPLE, "备份内容应等于原文件"
        audit = (bak.parent / "audit.log").read_text(encoding="utf-8")
        assert "glm-4-flash -> glm-5.3-flash" in audit, audit

        # 可重复：在预设之间再切一次，多留一份备份、不覆盖旧的
        res2 = mc.apply_model(env, "glm-4.7-flash")
        assert res2["old"] == "glm-5.3-flash" and res2["backup"] != res["backup"], res2
        assert "TEXT_MODEL=glm-4.7-flash" in env.read_text(encoding="utf-8")
        assert bak.exists(), "旧备份不应被覆盖"
        # 旧模型不在预设里 → 页面不能切回去（要回滚就用备份文件），给出明确原因
        try:
            mc.apply_model(env, "glm-4-flash")
            raise AssertionError("旧模型不在预设里应拒绝")
        except ValueError as exc:
            assert "不在可选列表" in str(exc), str(exc)

        # UTF-8 BOM 保留
        bom_env = root / "bom.env"
        bom_env.write_bytes(b"\xef\xbb\xbf" + SAMPLE.encode("utf-8"))
        mc.apply_model(bom_env, "glm-4.7-flash")
        raw = bom_env.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf") and "TEXT_MODEL=glm-4.7-flash".encode() in raw

        # 4) 非支持平台只读
        other = root / "other.env"
        other.write_text("TEXT_BASE_URL=https://api.deepseek.com/v1\nTEXT_MODEL=deepseek-chat\nTEXT_API_KEY=x\n", encoding="utf-8")
        st2 = mc.build_state(other)
        assert not st2["providerSupported"] and not st2["canApply"] and st2["presets"] == [], st2
        try:
            mc.apply_model(other, "glm-5.3-flash")
            raise AssertionError("非支持平台应拒绝")
        except ValueError as exc:
            assert "不在本页支持" in str(exc), str(exc)

        # 5) 没有生效的 TEXT_MODEL 行 → 追加
        env3 = root / "append.env"
        env3.write_text("TEXT_API_KEY=x\nTEXT_BASE_URL=https://open.bigmodel.cn/api/paas/v4/\n", encoding="utf-8")
        res3 = mc.apply_model(env3, "glm-4.7-flash")
        assert res3["old"] == "" and env3.read_text(encoding="utf-8").endswith("TEXT_MODEL=glm-4.7-flash\n")

        # 6) HTTP 端到端
        http_dir = root / "http"
        http_dir.mkdir()
        http_env = http_dir / ".env"
        http_env.write_bytes(SAMPLE.encode("utf-8"))
        server, token = mc.create_server(http_env, 0)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(base + "/", timeout=5) as resp:
                html = resp.read().decode("utf-8")
                assert "default-src 'none'" in (resp.headers.get("Content-Security-Policy") or "")
                assert "no-store" in (resp.headers.get("Cache-Control") or "")
            assert f'content="{token}"' in html and html.count("__UI_TOKEN__") == 1, "页面应把 token 注入 meta，且保留 JS 里的占位检测字面量（不能全局替换）"

            def call(method, path, body=None, with_token=True, ctype="application/json"):
                data = json.dumps(body if body is not None else {}).encode("utf-8") if method == "POST" else None
                req = urllib.request.Request(base + path, data=data, method=method)
                if data is not None:
                    req.add_header("Content-Type", ctype)
                if with_token:
                    req.add_header("X-UI-Token", token)
                try:
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode("utf-8"))
                except urllib.error.HTTPError as exc:
                    return exc.code, json.loads(exc.read().decode("utf-8"))

            code, _ = call("GET", "/api/state", with_token=False)
            assert code == 403, code
            code, data = call("GET", "/api/state")
            assert code == 200 and data["model"] == "glm-4-flash", (code, data)
            code, _ = call("POST", "/api/apply", {"model": "glm-5.3-flash"}, with_token=False)
            assert code == 403, code
            code, data = call("POST", "/api/apply", {"model": "evil-model"})
            assert code == 400 and "不在可选列表" in data["error"], (code, data)
            code, _ = call("POST", "/api/apply", {"model": "glm-5.3-flash"}, ctype="text/plain")
            assert code == 415, code
            assert http_env.read_bytes().decode("utf-8") == SAMPLE, "被拒请求不得改文件"
            code, data = call("POST", "/api/apply", {"model": "glm-5.3-flash"})
            assert code == 200 and data["new"] == "glm-5.3-flash", (code, data)
            assert "TEXT_MODEL=glm-5.3-flash" in http_env.read_text(encoding="utf-8")
            code, _ = call("POST", "/api/shutdown", {})
            assert code == 200, code
            thread.join(timeout=3)
            assert not thread.is_alive(), "shutdown 后服务线程应退出"
        finally:
            server.server_close()

        print("[selftest] PASS: 状态/白名单/备份/逐字节保留/可重复/只读平台/HTTP 鉴权与写入 全部通过")
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    run()
