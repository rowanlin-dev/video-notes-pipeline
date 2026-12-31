#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""video-notes-pipeline「写正文的模型」本机配置页（Generate UI，宿主中立）。

只做一件事：让用户在浏览器里从预设里选写正文的模型，确认后写回 .env 的 TEXT_MODEL。
- 仅用 Python 标准库；只监听 127.0.0.1；每次启动生成随机 token；校验 Host 头。
- 写入前备份到 .skill_backup/model-config/，原子替换，只改 TEXT_MODEL 行；不读/不回显 Key。

用法：
    python ui/model_config.py              # 起服务并打开浏览器
    python ui/model_config.py --no-open    # 只起服务，手动打开打印出来的地址
    python ui/model_config.py --env <path> # 指向另一份 .env（自检用）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
PAGE = HERE / "model-config.html"
BACKUP_REL = Path(".skill_backup") / "model-config"
MAX_BODY = 4096
CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
    "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'"
)

# 预设与价格：2026-12-29 核对 https://open.bigmodel.cn/pricing（元/百万 tokens，输入 / 输出）。
# 只列同 Key 同端点可切换的文本模型；换平台要换 Key 与端点，不在本页范围。
PROVIDERS = {
    "open.bigmodel.cn": {
        "label": "智谱 BigModel",
        "source": "智谱开放平台定价页（2026-12-29 核对）",
        "presets": [
            {
                "model": "glm-5.3-flash",
                "name": "GLM-5.3-Flash",
                "tier": "推荐 · 性价比",
                "recommended": True,
                "inputPrice": "0.8 元",
                "outputPrice": "2.8 元",
                "context": "1M",
                "note": "新一代模型，输出更便宜、上下文最长；一条十几分钟的视频约几分钱。",
            },
            {
                "model": "glm-4.7-flash",
                "name": "GLM-4.7-Flash",
                "tier": "免费先试",
                "recommended": False,
                "inputPrice": "免费",
                "outputPrice": "免费",
                "context": "200K",
                "note": "零成本；但单次输出仍可能偏短，适合先试链路或临时用。",
            },
            {
                "model": "glm-4.7-flashx",
                "name": "GLM-4.7-FlashX",
                "tier": "备选",
                "recommended": False,
                "inputPrice": "0.5 元",
                "outputPrice": "3 元",
                "context": "200K",
                "note": "输入单价更低，字幕很长、读多写少时合适。",
            },
            {
                "model": "glm-5.4",
                "name": "GLM-5.4",
                "tier": "旗舰",
                "recommended": False,
                "inputPrice": "8 元",
                "outputPrice": "28 元",
                "context": "1M",
                "note": "当前最强档，质量最高，单价约为性价比档的十倍；预算充足再选。",
            },
        ],
    }
}


def parse_env(text: str) -> dict:
    """读 .env 的生效键值（忽略注释行；去引号；后出现的覆盖先出现的）。"""
    values = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        key, val = s.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            values[key] = val
    return values


def _provider_for(host: str):
    if not host:
        return None, None
    for pid, info in PROVIDERS.items():
        if host == pid or host.endswith("." + pid):
            return pid, info
    return None, None


def read_env_bytes(env_path: Path):
    """返回 (带 BOM 标志, 文本)。只支持 UTF-8；读不出就报带原因的错误，不瞎猜编码。"""
    raw = env_path.read_bytes()
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        return had_bom, raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("读不出 .env：看起来不是 UTF-8 编码。请把 .env 另存为 UTF-8 后再试。")


def set_env_value(text: str, key: str, value: str) -> str:
    """按行替换所有生效的 `KEY=...`；保留每一行的原换行符与其它内容；没有就追加。"""
    pattern = re.compile(r"^\s*" + re.escape(key) + r"\s*=")
    out = []
    replaced = False
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        if pattern.match(body):
            out.append(f"{key}={value}{ending}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += "\n"
        out.append(f"{key}={value}\n")
    return "".join(out)


def build_state(env_path: Path) -> dict:
    """给页面的只读快照；永远不含 Key 内容。"""
    exists = env_path.exists()
    values = parse_env(read_env_bytes(env_path)[1]) if exists else {}
    model = values.get("TEXT_MODEL", "")
    host = urlparse(values.get("TEXT_BASE_URL", "")).hostname or ""
    pid, info = _provider_for(host)
    presets = []
    if info:
        for p in info["presets"]:
            item = dict(p)
            item["current"] = item["model"] == model
            presets.append(item)
    return {
        "envExists": exists,
        "model": model,
        "host": host,
        "keySet": bool(values.get("TEXT_API_KEY", "")),
        "provider": {
            "id": pid or "",
            "label": info["label"] if info else (host or "未配置"),
            "source": info["source"] if info else "",
        },
        "providerSupported": bool(info),
        "canApply": bool(info),
        "presets": presets,
    }


def apply_model(env_path: Path, model: str) -> dict:
    """校验白名单 → 备份 → 原子替换 TEXT_MODEL 行 → 记审计。失败不留下半截改动。"""
    model = str(model or "").strip()
    if not model:
        raise ValueError("没有选模型：请先在页面上点选一个模型再点写入。")
    if not env_path.exists():
        raise ValueError("找不到 .env。请先把 .env.example 复制成 .env 并填好 API Key。")
    had_bom, text = read_env_bytes(env_path)
    values = parse_env(text)
    host = urlparse(values.get("TEXT_BASE_URL", "")).hostname or ""
    _pid, info = _provider_for(host)
    if not info:
        raise ValueError("当前 .env 的接口地址不在本页支持的平台里，页面改不了。请手动编辑 .env 的 TEXT_MODEL。")
    old = values.get("TEXT_MODEL", "")
    if model == old:
        raise ValueError(f"现在用的就是 {model}，不需要切换，没有改动 .env。")
    if model not in [p["model"] for p in info["presets"]]:
        raise ValueError("这个模型不在可选列表里，没有改动 .env。请从页面给出的预设里选一个。")

    backup_dir = env_path.parent / BACKUP_REL
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = backup_dir / f"{env_path.name}-{stamp}.bak"
        n = 1
        while backup.exists():
            backup = backup_dir / f"{env_path.name}-{stamp}-{n}.bak"
            n += 1
        shutil.copy2(env_path, backup)
    except OSError as exc:
        raise ValueError(
            f"没能备份 .env（{exc.strerror or exc}），为了安全没有写入。"
            f"请确认 {backup_dir} 可写后重试。"
        )

    new_text = set_env_value(text, "TEXT_MODEL", model)
    payload = new_text.encode("utf-8")
    if had_bom:
        payload = b"\xef\xbb\xbf" + payload
    tmp = env_path.with_name(f".{env_path.name}.tmp-{secrets.token_hex(4)}")
    try:
        tmp.write_bytes(payload)
        os.replace(tmp, env_path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise ValueError(
            f"没能写入 .env（{exc.strerror or exc}），原文件未变。请确认 .env 没被其它程序占用后重试。"
        )

    try:  # 审计只做尽力而为，写不进不影响已成功的切换
        with (backup_dir / "audit.log").open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')}\t{old or '(空)'} -> {model}\t{backup.name}\n")
    except OSError:
        pass

    return {"ok": True, "old": old, "new": model, "backup": backup.name, "env": str(env_path)}


def make_handler(env_path: Path, token: str, state: dict):
    class Handler(BaseHTTPRequestHandler):
        server_version = "VideoNotesModelConfig/1.0"

        def log_message(self, fmt, *args):  # 不刷访问日志，只留页面里的业务提示
            pass

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            return host.startswith("127.0.0.1:") or host.startswith("localhost:")

        def _token_ok(self) -> bool:
            return secrets.compare_digest(self.headers.get("X-UI-Token", ""), token)

        def _send(self, code: int, body: bytes, ctype: str, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, code: int, obj: dict):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):
            if not self._host_ok():
                self._json(403, {"error": "只接受本机访问，没有读取任何配置。"})
                return
            path = urlparse(self.path).path
            if path in ("/", "/index.html", "/model-config.html"):
                # 只替换 meta 标签那一处：JS 里还留着 '__UI_TOKEN__' 字面量用于判断「是否已注入」，全局替换会把它一起换掉
                html = state["page_html"].replace('content="__UI_TOKEN__"', f'content="{token}"', 1)
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8", {"Content-Security-Policy": CSP})
                return
            if path == "/api/state":
                if not self._token_ok():
                    self._json(403, {"error": "页面凭证已失效（服务可能重启过）。请重新运行启动命令，用新打印的地址打开页面。"})
                    return
                try:
                    self._json(200, build_state(env_path))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                except OSError as exc:
                    self._json(500, {"error": f"读不出 .env（{exc.strerror or exc}）。请确认文件没被其它程序独占后刷新页面。"})
                return
            self._json(404, {"error": "没有这个地址，没有读取任何配置。"})

        def do_POST(self):
            if not self._host_ok():
                self._json(403, {"error": "只接受本机访问，没有改动 .env。"})
                return
            if not self._token_ok():
                self._json(403, {"error": "页面凭证已失效，或这次操作不是从本页面发起的，已拒绝。请重新运行启动命令并用新地址打开页面。"})
                return
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                self._json(415, {"error": "请求格式不对，没有改动 .env。请刷新页面重试。"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self._json(413, {"error": "请求内容过大，没有改动 .env。"})
                return
            raw = self.rfile.read(length) if length else b"{}"
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"error": "请求内容读不出来，没有改动 .env。请刷新页面重试。"})
                return
            if not isinstance(data, dict):
                self._json(400, {"error": "请求内容格式不对，没有改动 .env。请刷新页面重试。"})
                return
            path = urlparse(self.path).path
            if path == "/api/apply":
                try:
                    result = apply_model(env_path, data.get("model", ""))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                except OSError as exc:
                    self._json(500, {"error": f"操作 .env 时出错（{exc.strerror or exc}），原文件未改。请确认它没被其它程序占用后重试。"})
                    return
                self._json(200, result)
                return
            if path == "/api/shutdown":
                self._json(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self._json(404, {"error": "没有这个地址，没有改动 .env。"})

    return Handler


def create_server(env_path: Path, port: int = 0, page_html: str | None = None):
    page = page_html if page_html is not None else PAGE.read_text(encoding="utf-8")
    if "__UI_TOKEN__" not in page:
        raise RuntimeError("ui/model-config.html 缺少页面凭证占位符，无法安全连接本机服务。")
    token = secrets.token_urlsafe(18)
    handler = make_handler(Path(env_path), token, {"page_html": page})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server, token


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    parser = argparse.ArgumentParser(description="视频笔记 skill：写正文模型的本机配置页")
    parser.add_argument("--env", default=str(SKILL_ROOT / ".env"), help=".env 路径（默认 skill 根目录下的 .env）")
    parser.add_argument("--port", type=int, default=0, help="监听端口，默认由系统分配")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)

    env_path = Path(args.env).resolve()
    try:
        server, _token = create_server(env_path, args.port)
    except OSError as exc:
        print(f"[model-config] 起不来：{exc.strerror or exc}。请换一个端口参数（--port <端口>）后重试。", file=sys.stderr)
        return 2
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"[model-config] 配置页已启动：{url}")
    print(f"[model-config] 读取的配置：{env_path}")
    print("[model-config] 在页面里点「关闭配置服务」或按 Ctrl+C 结束。")
    sys.stdout.flush()
    if not args.no_open:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    print("[model-config] 已退出。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
