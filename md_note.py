#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Markdown 图文笔记生成器
=======================
把「精选帧 + 图内文字提取 + 字幕全文」融合成一份结构化 Markdown 笔记，
每张配图下方带 B站时间戳跳转链接。

用法：
  python md_note.py \
    --bvid BV1xx411c7mD --page 1 --title "视频标题" \
    --final-dir ./frames/p1/final \
    --origin-map ./frames/p1/selected/_origin_map.json \
    --extract-json ./workspace/vision_extract_p1.json \
    --subtitle ./workspace/BV1xx411c7mD_p1_subtitles.txt \
    --output ./output/note.md
"""
import os
import re
import sys
import json
import argparse
from pathlib import Path

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

# 学科自适应：从 scripts/ 导入模板 + 分类 + 字数预算
sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
try:
    from note_subject import (SUBJECT_TEMPLATES, AUDIENCE_LABELS,
                              classify_profile, classify_subject, compute_note_budget)
except Exception:
    SUBJECT_TEMPLATES = {}
    AUDIENCE_LABELS = {"informed": "有相关常识的读者"}
    def classify_profile(*a, **k):
        return {"subject": "general", "audience": "informed", "reason": "降级"}
    def classify_subject(*a, **k): return "general"
    def compute_note_budget(*a, **k): return (1200, 2400)

try:
    from outline_ext import resolve_template
except Exception:
    def resolve_template(template, *a, **k): return template


# ---------------------------------------------------------------- 时间戳解析
# extract_frames.py 的 seconds_to_time() 产出 "MMmSSs"（分钟数可超过 60），
# 帧名形如 frame_0007_01m23s.jpg
TS_MMSS_RE = re.compile(r"_(\d+)m(\d+)s")
# 兼容 HH-MM-SS 写法，便于将来换抽帧器
TS_HMS_RE = re.compile(r"_(\d{2})-(\d{2})-(\d{2})")


def parse_ts(origin_name: str, index: int, interval: int) -> int:
    """从原始帧名解析秒数；解析不到则按 index*interval 推算（fixed 模式）。"""
    name = origin_name or ""
    m = TS_MMSS_RE.search(name)
    if m:
        mm, s = (int(x) for x in m.groups())
        return mm * 60 + s
    m = TS_HMS_RE.search(name)
    if m:
        h, mm, s = (int(x) for x in m.groups())
        return h * 3600 + mm * 60 + s
    return max(0, (index - 1) * interval)


def fmt_ts(sec: int) -> str:
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def frame_index(name: str) -> int:
    m = re.search(r"frame_(\d+)", name)
    return int(m.group(1)) if m else 0


def _as_text(v) -> str:
    """视觉模型偶尔把 description 等字段返回成 dict/list，统一压平成字符串。"""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        return "；".join(_as_text(x) for x in v if x is not None).strip()
    if isinstance(v, dict):
        return "；".join(f"{k}: {_as_text(val)}" for k, val in v.items()).strip()
    return str(v).strip()


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


# ---------------------------------------------------------------- 数据装载
def load_frames(final_dir, origin_map_path, extract_json, scores_json, interval, bvid, page, source_url=""):
    """汇总每一帧的：文件名、时间戳、主题、关键词、图内文字。"""
    origin_map = {}
    if origin_map_path and Path(origin_map_path).exists():
        origin_map = json.load(open(origin_map_path, encoding="utf-8"))

    extracted = {}
    if extract_json and Path(extract_json).exists():
        extracted = json.load(open(extract_json, encoding="utf-8"))

    scores = {}
    sel_file = Path(final_dir) / "_selected.json"
    if sel_file.exists():
        scores = json.load(open(sel_file, encoding="utf-8")).get("scores", {})
    elif scores_json and Path(scores_json).exists():
        scores = json.load(open(scores_json, encoding="utf-8"))

    frames = []
    for img in sorted(Path(final_dir).glob("*.jpg"), key=lambda p: frame_index(p.name)):
        name = img.name
        idx = frame_index(name)
        # 优先用 origin_map 还原的原始帧名（含时间戳）；缺失时退回用本帧文件名自身解析
        sec = parse_ts(origin_map.get(name, name), idx, interval)
        info = extracted.get(name, {}) or {}
        sinfo = scores.get(name, {}) or {}
        # 时间戳跳转链接：优先用用户提供的原视频在线链接（B 站分享链接 + t=秒数）；
        # 未提供时 B 站视频用 bvid 拼链接，本地视频不生成链接（避免打开无内容的假链接）
        url = ""
        if source_url:
            sep = "&" if "?" in source_url else "?"
            url = f"{source_url}{sep}t={sec}"
        elif not _is_local_bvid(bvid):
            url = f"https://www.bilibili.com/video/{bvid}/?p={page}&t={sec}"
        frames.append({
            "file": name,
            "path": str(img),
            "seconds": sec,
            "timestamp": fmt_ts(sec),
            "url": url,
            "theme": info.get("theme") or sinfo.get("theme") or "",
            "keywords": _as_list(sinfo.get("keywords") or info.get("keywords")),
            "content": _as_text(info.get("text") or info.get("content") or
                               info.get("description")),
            "concepts": _as_list(info.get("concepts")),
            "formulas": _as_list(info.get("formulas")),
            "reasoning": _as_text(info.get("reasoning")),
            "tables": _as_list(info.get("tables")),
            "score": sinfo.get("score", 0),
            # 图内文字提取失败（429/超时等）时保留标记：配图仍可用，
            # 但简报要提示「仅有主题词，无图中文字」，避免正文臆造图内信息
            "extract_error": str(info.get("error") or "").strip(),
        })
    return frames


def load_subtitle(path, limit=60000):
    if not path or not Path(path).exists():
        return ""
    text = Path(path).read_text(encoding="utf-8", errors="ignore").strip()
    if len(text) > limit:
        head = text[: int(limit * 0.6)]
        tail = text[-int(limit * 0.4):]
        text = head + "\n\n...（中段省略）...\n\n" + tail
    return text


def parse_subtitle_entries(path):
    """解析字幕 .txt 为 [(秒, 文本), ...]；忽略 # 头行。用于长视频切块。
    支持两种时间戳格式：
      - extract_frames 默认产出的 'MMmSSs'（分钟数可超过 60，如 [186m00s]）
      - 兼容 'HH:MM:SS' / 'MM:SS'
    """
    if not path or not Path(path).exists():
        return []
    entries = []
    for line in Path(path).read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^\[(\d+)m(\d+)s\]", line)          # MMmSSs
        if m:
            sec = int(m.group(1)) * 60 + int(m.group(2))
        else:
            m = re.match(r"^\[(?:(\d+):)?(\d+):(\d+)\]", line)  # HH:MM:SS / MM:SS
            if not m:
                continue
            sec = (int(m.group(1) or 0)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        txt = line[line.rfind("]") + 1:].strip()
        if txt:
            entries.append((sec, txt))
    return entries


def split_segments(entries, duration, seg_min=25, max_seg=12, min_seg=None):
    """按时长把字幕切成若干段，返回 [(start_sec, end_sec, idx), ...]。
    min_seg 默认 = max(1, round(last / (seg_min * 60))) 即不强制小于视频自然分段数，
    避免短视频被硬切成 3 段。"""
    if not entries:
        return []
    last = entries[-1][0] or (duration or 0)
    if last < 60:
        last = max(last, 60)
    n = max(1, round(last / (seg_min * 60)))
    if min_seg is None:
        min_seg = max(1, n)  # 不强制多于自然分段数
    n = min(max(n, min_seg), max_seg)
    bounds = [round(last * i / n) for i in range(n + 1)]
    return [(bounds[i], bounds[i + 1], i + 1) for i in range(n)]


# ---------------------------------------------------------------- 学科自适应 prompt 拼装
# 图文穿插占位符：发给模型的必须是双花括号 {{FRAME:文件名}}（与 inject_frames 的宽松正则匹配）。
# 这里用普通字符串常量，避免 f-string 把双花括号误转义。
_FRAME_RULE = (
    "★ 最重要的一条：图文必须穿插 ★\n"
    "上面每张截图，都要在正文中它对应的那段内容处，单独一行插入占位符：\n"
    "    {{FRAME:文件名}}\n"
    "例如写到某个概念处，就在那一段后单独起一行写 `{{FRAME:frame_0003.jpg}}`。\n"
    "- 每张截图恰好插入一次，不能漏也不能重复。\n"
    "- 占位符必须独占一行，前后各空一行。\n"
    "- 严禁把所有占位符堆在文章末尾——必须分散在正文各处。\n"
    "- 截图已按时间顺序给出，插入顺序应与之大致一致。"
)
_NO_FRAME_NOTE = (
    "（本视频无配图，需要你生成 Mermaid 图来辅助说明。"
)
# 脑图生成规则：有截图时也适用的部分（图文并存模式下同样要求）。
_MINDMAP_RULE = (
    "对于以下内容类型，请生成对应的 Mermaid 代码块（用 ```mermaid 标记）：\n"
    "  - 全局结构/大纲：用 `mindmap` 语法，放在文章最开头（# 标题下方，所有小节之前）\n"
    "  - 各小节结构/大纲：用 `mindmap` 语法，放在该小节标题（## 或 ###）下方，作为该节的概述\n"
    "  - 流程步骤：用 `flowchart LR` 或 `flowchart TD`\n"
    "  - 系统架构：用 `flowchart TD`（含 subgraph）\n"
    "  - 时间演进：用 `timeline`\n"
    "  - 分类/集合：用 `flowchart TD` + 子图\n"
    "Mermaid 代码块必须放在对应内容段落的开头（紧跟标题之后），不要堆在段落末尾或文末。\n"
    "语法注意：`mindmap` 块内只用缩进表示层级，禁止写 `subgraph ... end`，禁止用 `-->`/`->` 箭头；"
    "这些是 flowchart 语法，混进 mindmap 会导致渲染失败。"
)
_MERMAID_PLACEHOLDER_RULE = (
    "脑图同样占用全篇统一的图号序列（与截图一起排，不另起 1），"
    "可用 `![图 N 描述](images/图_N_描述.svg)` 占位或直接引用已渲染的 SVG。"
)
# 无截图时：脑图是唯一视觉元素，要求明确且占位说明必须给全。
_NO_FRAME_FULL = _NO_FRAME_NOTE + _MINDMAP_RULE + "\n" + _MERMAID_PLACEHOLDER_RULE
# 有截图时：脑图作为补充，只在内容确实有结构/流程/层级时生成，不强求每节都画。
_MINDMAP_WITH_FRAME = (
    "★ 补充要求：在图文穿插之外，再用 Mermaid 图补充说明结构性内容 ★\n"
    "本视频有截图，因此脑图是**补充**手段而非唯一视觉元素：\n"
    "- 文章最开头（标题下方、所有小节之前）生成 1 个全局 `mindmap` 大纲图。\n"
    "- 只有当某小节确实存在流程/层级/架构/时间线关系时，才在该小节标题下补充对应 Mermaid 图；\n"
    "  纯概念解释、简单罗列的段落**不要**画图。宁可少而精，不要为凑数硬画。\n"
    + _MINDMAP_RULE.replace("请生成对应的 Mermaid 代码块", "补充对应的 Mermaid 代码块")
    + "\n" + _MERMAID_PLACEHOLDER_RULE
    + "\n- 脑图数量控制在 1-4 个，与截图互相补充；截图仍按上面的规则正常穿插。"
)


def build_prompt(title, frames_desc, subtitle, template, target_range, has_frames, sub_level=2,
                  mind_map=False, context="", audience="informed", requirement=""):
    """按学科模板 + 目标字数拼装笔记生成 prompt（保留图文穿插规则）。

    三种视觉模式：
      - has_frames=False（有截图=false，无截图）→ 纯脑图文，脑图是唯一视觉元素
      - has_frames=True 且 mind_map=True       → 图文 + 脑图并存（短视频默认）
      - has_frames=True 且 mind_map=False      → 纯截图图文（旧行为）

    sub_level: 小节标题层级（切块章节内用 3=###，单篇用 2=##）。"""
    h = "#" * sub_level
    role = template.get("role", "你是一名擅长做学习笔记的助手。")
    label = template.get("label", "通用")
    outline = template.get("outline", ["内容概要", "核心内容", "核心要点回顾"])
    guidance = template.get("guidance", "用通俗语言讲清机制，突出可迁移结论。")

    head = (f"{role}\n\n"
            f"请基于以下素材，写一份结构清晰、可直接入知识库的 Markdown 笔记。"
            f"本视频学科归类为「{label}」，目标读者为「{AUDIENCE_LABELS.get(audience, audience)}」，"
            f"请据此决定术语密度、铺垫深度与讲法。\n\n"
            f"【视频标题】{title}\n\n")
    if requirement:
        head += (f"【用户补充要求（最高优先级，必须满足；与下面通用要求冲突时以本条为准）】\n"
                 f"{requirement}\n\n")
    if context:
        head += (f"【作者原文 / 作品简介（作者自述，可能与字幕重复，作为补充参考；"
                 f"若与字幕冲突以字幕为准）】\n{context}\n\n")
    if has_frames:
        head += (f"【视频关键截图】（已按时间顺序排列，每张图带编号、时间点、主题与图中文字）\n"
                 f"{frames_desc}\n\n")
    head += f"【字幕全文】\n{subtitle}\n\n"

    outline_txt = "\n".join(f"{i}. {s}" for i, s in enumerate(outline, 1))
    parts = ["写作要求："]
    if has_frames:
        parts.append(_FRAME_RULE)
        if mind_map:
            parts.append(_MINDMAP_WITH_FRAME)
    else:
        # 无截图时脑图必须生成（此时不生成就等于没有任何视觉内容）
        parts.append(_NO_FRAME_FULL)
    parts.append(
        f"结构要求（按以下大纲组织；这是按本视频内容拟定的骨架，小节可依素材合并/拆分，"
        f"每节一个 `{h}` 标题并带真实时间范围）：\n"
        f"{outline_txt}")
    parts.append(f"学科专属要求：\n{guidance}")
    parts.append(
        "其余通用要求：\n"
        f"1. 用 Markdown 输出，从{h}级标题 `{h}` 开始（不写一级标题，不用代码块包裹整篇）。\n"
        "2. 正文按知识点分节，逻辑连贯、有信息密度，避免复述口语。\n"
        "   ★ 完整性优先：字幕中出现的每个演示、命令、配置文件、报错与修复、方案对比、"
        "讲师强调的坑都必须写进正文；禁止用「略」「不再赘述」「详见后文」跳过，"
        "禁止把多段技术内容压成一句概括。\n"
        "3. 每个小节标题应包含该段内容在视频中的时间范围，格式如 `[00:00-06:19]`，放在标题末尾。\n"
        "   示例：`### 1. AI 时代的前端变革 [00:00-06:19]`\n"
        "   时间范围必须从字幕真实时间戳推导，且时间线要覆盖素材全程，"
        "不得只写前半段，也不得凭空编造时间。\n"
        "4. 若截图/字幕里是流程图、架构图、公式、代码或操作步骤，要在正文用文字把逻辑讲清，让人不看图也懂。\n"
        "5. 不出现「本视频」「UP主」「这个视频」之类口语，直接讲内容本身。\n"
        "6. 全文简体中文。")
    lo, hi = target_range
    parts.append(
        f"★ 篇幅参考：约 {lo}–{hi} 字（区间，不是硬指标）。"
        "先按内容与读者决定大纲与讲法，篇幅自然落在这个区间即可。"
        f"明显低于 {lo} 字通常意味着有内容被压缩或遗漏；明显高于 {hi} 字通常意味着"
        "重复或注水。信息密度优先，不要为凑字数展开无关内容。"
        "字幕覆盖率是硬指标：每 5 分钟内容都必须有对应段落。")
    return head + "\n".join(parts) + "\n"


def build_frames_desc(frames):
    lines = []
    for f in frames:
        parts = [f"- 文件名: {f['file']} | 时间点: {f['timestamp']}"]
        if f["theme"]:
            parts.append(f"  主题: {f['theme']}")
        if f["keywords"]:
            parts.append(f"  关键词: {', '.join(map(str, f['keywords']))}")
        if f["content"]:
            parts.append(f"  图中文字: {f['content'][:900]}")
        if f.get("concepts"):
            cs = "; ".join(str(c) for c in f["concepts"][:6])
            parts.append(f"  图中概念: {cs[:700]}")
        if f.get("formulas"):
            parts.append(f"  图中公式: {'; '.join(str(x) for x in f['formulas'][:6])}")
        if f.get("reasoning") and f["reasoning"].lower() not in ("none", "无"):
            parts.append(f"  图中逻辑链: {f['reasoning'][:500]}")
        if f.get("tables"):
            try:
                for t in f["tables"][:2]:
                    cap = t.get("caption") or "表格"
                    hd = ", ".join(map(str, t.get("headers", [])))
                    parts.append(f"  图中表格({cap}): 列[{hd}] 共{len(t.get('rows', []))}行")
            except Exception:
                pass
        lines.append("\n".join(parts))
    return "\n".join(lines)


def build_overview_prompt(title, label, seg_summaries):
    """用各段小结首句合成全局「内容概要」（小上下文、低成本）。"""
    lines = "\n".join(f"{i}. （{ts}–{ts2}）{summary}"
                      for i, (ts, ts2, summary) in enumerate(seg_summaries, 1))
    return (
        "你是笔记总编辑。下面是一支长视频各时间段的小结首句，请据此写一段 "
        "3-5 句的全局「内容概要」，概括整支视频的主题与脉络（写成连贯段落，不要列点）。\n\n"
        f"【视频标题】{title}\n"
        f"【学科】{label}\n\n"
        "各时间段小结：\n" + lines + "\n"
    )


def _is_local_bvid(bvid: str) -> bool:
    """非 B 站作品（本地视频 local_*、小红书 xhs_* 等）不拼 B 站跳转链接。"""
    return bool(bvid) and (bvid.startswith("local_") or not re.match(r"^BV[0-9A-Za-z]+$", bvid))


def _brief_frames_list(frames, bvid):
    """把帧信息压成简报用的精简结构（含跳转链接，本地视频无链接）。"""
    is_loc = _is_local_bvid(bvid)
    out = []
    for f in frames:
        out.append({
            "file": f["file"],
            "timestamp": f["timestamp"],
            "jump_url": "" if is_loc else f.get("url", ""),
            "theme": f["theme"],
            "keywords": f["keywords"],
            "content": f["content"],
        })
    return out


def emit_brief(title, bvid, page, frames, subtitle, template, target_range,
               entries, segs, args, mind_map=False, context="", audience="informed",
               requirement=""):
    """Agent 原生模式：把笔记生成所需的全部素材 + 写作 SPEC 导出为
    _brief.md（人/Agent 可读）与 _brief.json（结构化），供宿主 Agent 自带模型
    撰写笔记，全程不调用外部 LLM。返回 (brief_md, brief_json) 路径。"""
    out = Path(args.output).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    brief_md = out.with_name("_brief.md")
    brief_json = out.with_name("_brief.json")
    is_loc = _is_local_bvid(bvid)

    comment_text = ""
    if args.comment_block and Path(args.comment_block).exists():
        comment_text = Path(args.comment_block).read_text(
            encoding="utf-8", errors="ignore").strip()

    payload = {
        "schema": "video-notes-pipeline/brief@1",
        "mode": "agent-native",
        "title": title,
        "bvid": bvid,
        "page": page,
        "is_local": is_loc,
        "subject_label": template.get("label"),
        "audience": audience,
        "audience_label": AUDIENCE_LABELS.get(audience, audience),
        "requirement": requirement,
        "context": context,
        "source_label": getattr(args, "source_label", "") or "",
        "source_link": getattr(args, "source_link", "") or "",
        "target_range": list(target_range),
        "target_chars": int(sum(target_range) / 2),
        "failed_extract": [f["file"] for f in frames if f.get("extract_error")],
        "img_prefix": args.img_prefix,
        "output": str(out),
        "outline": template.get("outline", []),
        "guidance": template.get("guidance", ""),
        "frames": _brief_frames_list(frames, bvid),
        "subtitle": subtitle,
        "comment_block": comment_text,
        "chunked": len(segs) > 1,
        "mind_map": bool(mind_map),
        "mindmap_spec": (_MINDMAP_WITH_FRAME if frames else _NO_FRAME_FULL) if mind_map else "",
    }
    if len(segs) > 1:
        seg_payload = []
        for (s0, s1, idx) in segs:
            seg_entries = [(sec, t) for (sec, t) in entries if s0 <= sec < s1]
            seg_sub = "\n".join(f"[{fmt_ts(sec)}] {t}" for sec, t in seg_entries)
            seg_frames = [f for f in frames if s0 <= f["seconds"] < s1]
            weight = len(seg_entries) / (len(entries) or 1)
            seg_lo = max(400, int(target_range[0] * weight))
            seg_hi = max(seg_lo + 300, int(target_range[1] * weight))
            seg_payload.append({
                "index": idx,
                "start": fmt_ts(s0), "end": fmt_ts(s1),
                "subtitle": seg_sub or "（本段无字幕，请仅依据截图信息撰写）",
                "frames": _brief_frames_list(seg_frames, bvid),
                "target_range": [seg_lo, seg_hi],
            })
        payload["segments"] = seg_payload

    brief_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    brief_md.write_text(_render_brief_md(payload), encoding="utf-8")
    return brief_md, brief_json


def _render_brief_md(p):
    is_loc = p["is_local"]
    n_img = len(p["frames"])
    L = []
    L.append("# 视频笔记生成简报（Agent 原生模式）")
    L.append("")
    L.append("> 本简报由 `video-notes-pipeline` 生成。**宿主 Agent 请用自身模型**按下方"
             "【写作 SPEC】撰写 Markdown 笔记，全程无需任何外部 LLM API Key。")
    L.append(">")
    L.append("> 撰写完成后：")
    L.append(f"> 1. 把笔记写入 `{p['output']}`")
    L.append(f"> 2. 运行 `python md2pdf.py --input \"{p['output']}\"` 渲染 PDF")
    L.append("")
    L.append("## 基本信息")
    L.append(f"- 视频标题：{p['title']}")
    if p.get("source_label"):
        link = f"（{p['source_link']}）" if p.get("source_link") else ""
        L.append(f"- 来源：{p['source_label']}{link}")
    elif is_loc:
        L.append("- 来源：本地视频（无在线跳转链接）")
    else:
        L.append(f"- 来源：B站 `{p['bvid']}` · 分P {p['page']}")
    L.append(f"- 学科归类：{p['subject_label']}")
    L.append(f"- 目标受众：{p.get('audience_label') or '有相关常识的读者'}")
    rng = p.get("target_range") or [p.get("target_chars", 0)]
    L.append(f"- 篇幅参考：约 **{rng[0]}–{rng[-1]}** 字（区间，不是硬指标）")
    L.append(f"- 配图相对目录（相对本笔记）：`{p['img_prefix']}/`")
    L.append(f"- 输出文件：`{p['output']}`")
    L.append(f"- 配图数量：{n_img} 张")
    if p.get("requirement"):
        L.append("- **用户补充要求（最高优先级，必须满足）**：" + p["requirement"])
    L.append("")
    if p.get("requirement"):
        L.append("## 用户补充要求（最高优先级，必须满足）")
        L.append("")
        L.append(p["requirement"])
        L.append("")
    L.append("## 写作 SPEC（必须遵循）")
    L.append("")
    L.append("1. **文件开头**：先写一级标题 `# {标题}`，紧接着一行来源说明，再 `---` 分隔线，然后是正文。来源说明格式：")
    if p.get("source_label"):
        link = f"：[{p['source_label']}]({p['source_link']})" if p.get("source_link") else f"：{p['source_label']}"
        L.append(f"   `> 来源{link} · 共 {n_img} 张图解`")
    elif is_loc:
        L.append(f"   `> 来源：本地视频 · 共 {n_img} 张图解`")
    else:
        L.append(f"   `> 来源：[{p['bvid']}](https://www.bilibili.com/video/{p['bvid']}/?p={p['page']}) · P{p['page']} · 共 {n_img} 张图解`")
    outline = p.get("outline") or ["内容概要", "核心内容", "核心要点回顾"]
    L.append("2. **结构要求**：以下为本视频的大纲骨架（按内容动态拟定或经验复用，模板只在兜底时使用）。按主题与受众决定讲法，"
             "可合并/拆分小节，但主线顺序与每层关注点要保留，不要为凑小节硬拆：")
    L.append("   " + " / ".join(outline))
    if p["chunked"]:
        L.append("   （长视频分块模式：最前面写一节 `## 内容概要` 概括全局；之后每个时间段各写一节"
                 " `## 第N段（起-止）`，内部用 `###` 小节。各时间段的素材见文末【分段时间线素材】。）")
    L.append("3. **图文穿插**（本视频有配图时）：每张截图在正文中它对应的内容处**单独一行**插入：")
    L.append("   `![图 N {主题}]({img_prefix}/{文件名})`")
    if not is_loc:
        L.append("   图片下方再单独一行加居中跳转链接（N 与上方一致）：")
        L.append("   `<div align=\"center\">图 N {主题} — <a href=\"{跳转链接}\" target=\"_blank\" rel=\"noopener noreferrer\">▶ {时间点}</a></div>`")
    L.append("   - 每张图**恰好插入一次**，分散在正文各处，严禁堆在文末。")
    L.append("   - **全篇所有图片共用一条编号序列**（截图与 Mermaid 图一起排），"
             "按正文出现顺序从 1 连续递增，不要另起编号，也不要跳号。")
    L.append("   - 若截图/字幕里是流程图、架构图、公式、代码或操作步骤，正文要用文字把逻辑讲清，让人不看图也懂。")
    if not p["frames"]:
        L.append("   （本视频无配图，忽略本条，写纯文字笔记。）")
    if p.get("mind_map"):
        L.append("4. **思维脑图（Mermaid）**：")
        for line in (p.get("mindmap_spec") or "").splitlines():
            if line.strip():
                L.append("   " + line)
        if p["frames"]:
            L.append("   - 图文与脑图并存：截图按第 3 条正常穿插，脑图作为结构性内容的补充。")
        else:
            L.append("   - 本视频无配图，脑图是唯一视觉元素，必须生成。")
    n_spec = 5 if p.get("mind_map") else 4
    L.append(f"{n_spec}. **学科专属要求**：" + (p.get("guidance") or "用通俗语言讲清机制，突出可迁移结论。"))
    L.append(f"{n_spec + 1}. **通用要求**：")
    L.append("   - 用 Markdown 输出，从 `##` 级标题开始（不写多余一级标题，不用代码块包裹整篇）。")
    L.append("   - 正文按知识点分节，逻辑连贯、有信息密度，避免复述口语。")
    L.append("   - **完整性优先**：字幕中的每个演示、命令、配置文件、报错与修复、方案对比、"
             "讲师强调的坑都必须写入，禁止用「略」「不再赘述」「详见后文」跳过，"
             "禁止把多段技术内容压成一句概括。")
    L.append("   - **时间线完整**：每个小节标题都带真实时间范围，且覆盖素材全程；"
             "不得只写前半段，不得凭空编造时间点。每 5 分钟内容都必须有对应段落。")
    L.append("   - 不出现「本视频」「UP主」「这个视频」之类口语，直接讲内容本身。")
    L.append("   - 全文简体中文。")
    rng = p.get("target_range") or [p.get("target_chars", 0)]
    L.append(f"{n_spec + 2}. **篇幅参考**：约 **{rng[0]}–{rng[-1]}** 字（**区间，不是硬指标**）。")
    L.append("   - 这个区间由「素材信息量 × 目标受众」推出，用来判断是否压缩过头或注水，"
             "不是必须写满的任务。先按主题与受众定大纲、定讲法，字数自然落位。")
    L.append(f"   - 明显低于 {rng[0]} 字，通常说明有内容被压缩或遗漏；"
             f"明显高于 {rng[-1]} 字，通常说明重复或注水。两者都应回看素材而不是硬凑。")
    if p.get("failed_extract"):
        L.append(f"   - 注意：以下截图的图内文字提取失败，只能依据主题与时间点使用，"
                 f"不要臆造图中细节：{'、'.join(p['failed_extract'])}")
    L.append("")

    if p["frames"]:
        L.append("## 关键截图（已按时间排序，供图文穿插引用）")
        L.append("")
        L.append("| 图号 | 文件名 | 时间点 | 跳转链接 | 主题 | 关键词 | 图中文字 |")
        L.append("| --- | --- | --- | --- | --- | --- | --- |")
        for i, f in enumerate(p["frames"], 1):
            link = f["jump_url"] or "（本地视频无链接）"
            kw = ", ".join(map(str, f["keywords"])) if f["keywords"] else ""
            content = (f["content"] or "").replace("\n", " ")[:400]
            L.append(f"| {i} | `{f['file']}` | {f['timestamp']} | {link} | {f['theme'] or '截图'} | {kw} | {content} |")
        L.append("")

    if p.get("chunked") and p.get("segments"):
        L.append("## 分段时间线素材")
        L.append("")
        L.append("请按下列时间段分别撰写 `## 第N段（起-止）` 章节（内部 `###` 小节），最后用一次轻量合成写最前的 `## 内容概要`。")
        L.append("")
        for seg in p["segments"]:
            seg_rng = seg.get("target_range") or [seg.get("target_chars", 0)]
            L.append(f"### 第{seg['index']}段（{seg['start']}–{seg['end']}）篇幅参考约 {seg_rng[0]}–{seg_rng[-1]} 字")
            L.append("")
            if seg["frames"]:
                L.append("本段截图（按时间排序）：")
                for f in seg["frames"]:
                    extra = f"；图中文字：{f['content'][:300]}" if f["content"] else ""
                    L.append(f"- `{f['file']}` @ {f['timestamp']} — {f['theme'] or '截图'}{extra}")
                L.append("")
            L.append("本段字幕：")
            L.append("")
            L.append(seg["subtitle"])
            L.append("")

    if p.get("context"):
        L.append("## 作者原文 / 作品简介（补充参考，可能与字幕重复，冲突时以字幕为准）")
        L.append("")
        L.append(p["context"])
        L.append("")

    L.append("## 字幕全文")
    L.append("")
    L.append(p["subtitle"] or "（无字幕）")
    L.append("")

    if p.get("comment_block"):
        L.append("## 评论区参考（可选，社会/哲学类才有价值；学习类可忽略）")
        L.append("")
        L.append(p["comment_block"])
        L.append("")

    return "\n".join(L) + "\n"


def generate_chunked(title, entries, frames, segs, template, target_range,
                     api_key, base_url, model, img_prefix, mind_map=False,
                     context="", audience="informed", requirement=""):
    """
    长视频切块生成：每段取自身字幕切片+该段帧，按学科模板独立生成一节（## 章节，
    内部 ### 小节），最后用一次轻量调用合成全局「内容概要」置于最前；插图全局统一编号。
    """
    n = len(segs)
    chapters = []
    seg_summaries = []
    total_entries = len(entries) or 1
    for (s0, s1, idx) in segs:
        seg_entries = [(sec, t) for (sec, t) in entries if s0 <= sec < s1]
        seg_sub = "\n".join(f"[{fmt_ts(sec)}] {t}" for sec, t in seg_entries)
        seg_frames = [f for f in frames if s0 <= f["seconds"] < s1]
        weight = len(seg_entries) / total_entries
        seg_lo = max(400, int(target_range[0] * weight))
        seg_hi = max(seg_lo + 300, int(target_range[1] * weight))
        # 章节内省略全局概述小节（全局概述放最前），小节用 ###
        chap_template = dict(template)
        outline = chap_template.get("outline", [])
        if len(outline) > 1:
            chap_template["outline"] = outline[1:]
        prompt = build_prompt(
            f"{title}（第{idx}/{n}段，{fmt_ts(s0)}–{fmt_ts(s1)}）",
            build_frames_desc(seg_frames) if seg_frames else "",
            seg_sub or "（本段无字幕，请仅依据截图信息撰写）",
            chap_template, (seg_lo, seg_hi), has_frames=bool(seg_frames), sub_level=3,
            mind_map=mind_map, context=context, audience=audience,
            requirement=requirement)
        print(f"[md] 生成第 {idx}/{n} 段（{fmt_ts(s0)}–{fmt_ts(s1)}，"
              f"{len(seg_entries)} 条字幕，{len(seg_frames)} 帧）...")
        body_i = strip_code_fence(call_llm(prompt, api_key, base_url, model))
        # 章节内小节统一升为 ###（章节本身用 ##），防止模型误用 ## 破坏层级
        body_i = re.sub(r"(?m)^(#{1,2})\s+",
                        lambda m: "#" * max(3, len(m.group(1))) + " ", body_i)
        chapters.append(f"## 第{idx}段（{fmt_ts(s0)}–{fmt_ts(s1)}）\n\n" + body_i)
        first = re.sub(r"[#>\*\s]+", " ", body_i).strip()[:120]
        seg_summaries.append((fmt_ts(s0), fmt_ts(s1), first))

    # 全局「内容概要」：一次轻量调用（输入仅为各段首句，上下文很小）
    overview = ""
    try:
        ov_prompt = build_overview_prompt(title, template.get("label", "通用"), seg_summaries)
        overview = strip_code_fence(call_llm(ov_prompt, api_key, base_url, model))
    except Exception as e:
        print(f"[warn] 全局概述生成失败，跳过：{e}")
        overview = "（概述生成失败）"

    full = "## 内容概要\n\n" + overview + "\n\n" + "\n\n".join(chapters)
    if frames:  # 全局统一插图编号
        full = inject_frames(full, frames, img_prefix)
    return full


def _balance_hint(model, msg):
    low = msg.lower()
    if "402" in msg or "余额" in msg or "insufficient" in low or "quota" in low:
        return RuntimeError(
            f"文本模型 {model} 调用失败（余额/额度不足）：{msg}\n"
            "处理建议：① 换上额度充足的 TEXT_MODEL；"
            "② 或改用 --emit-brief，由宿主 Agent 的模型撰写笔记（无需外部 Key）")
    return None


def call_llm(prompt, api_key, base_url, model, timeout=300):
    """调用 OpenAI 兼容的 /chat/completions 生成正文。

    优先用 openai SDK；未安装时自动退回 requests（已在 requirements.txt 中），
    避免「依赖全装好、跑到最后一步写正文才报『缺少 openai』」。
    """
    if OpenAI is None:
        import requests
        url = base_url.rstrip("/") + "/chat/completions"
        try:
            r = requests.post(
                url,
                headers={"Authorization": "Bearer " + api_key,
                         "Content-Type": "application/json"},
                json={"model": model,
                      "messages": [{"role": "user", "content": prompt}],
                      "temperature": 0.3},
                timeout=timeout,
            )
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")
            data = r.json()
            return (data["choices"][0]["message"]["content"] or "").strip()
        except Exception as e:
            hint = _balance_hint(model, str(e))
            raise hint or e

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout)
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.3,
        )
    except Exception as e:
        hint = _balance_hint(model, str(e))
        raise hint or e
    return resp.choices[0].message.content.strip()


def strip_code_fence(text):
    """去掉模型给整篇答案套的外层代码围栏。

    唯一例外：无截图笔记的全局 mindmap 会直接写在答案最开头。
    若不加判断就剥掉开头的 ```mermaid，正文里的代码块会残缺（只剩 closing fence），
    后续 extract_mermaid 也就抓不到它，于是脑图以裸代码形式混进正文。
    """
    t = text.strip()
    if not t.startswith("```") or t.startswith("```mermaid"):
        return t
    t = re.sub(r"^```[a-zA-Z]*\n", "", t)
    t = re.sub(r"\n```$", "", t)
    return t.strip()


# ---------------------------------------------------------------- 占位符替换
# 图号占位符：渲染时先写它，全文组装完毕后再按出现顺序替换成 1、2、3…
NO = "\x00NO\x00"

# 弱模型几乎不会严格照抄 {{FRAME:x}}，实测出现过这些变体：
#   {{FRAME:frame_0001.jpg}}   预期写法
#   【FRAME:frame_0001.jpg】   中文书名号
#   [FRAME:frame_0001.jpg]     半角方括号
#   （FRAME:frame_0001.jpg）   全角括号
#   （{{FRAME:frame_0001.jpg}}） 全角括号包着双花括号
#   ({{FRAME:frame_0001.jpg}})  半角括号包着双花括号
# 下面用宽松匹配兜住所有括号形式，只精准捕获文件名（落在 group(1)），
# 否则占位符会以纯文本形式残留在正文里。
FRAME_RE = re.compile(
    r"(?:【|\[|（|\(|\{)*\s*FRAME[：:]\s*"
    r"([A-Za-z0-9_][A-Za-z0-9_\-]*\.[A-Za-z0-9]+)"
    r"\s*(?:】|\]|）|\)|\})*"
)


def renumber(text):
    """按图片在最终文档中的实际出现顺序统一编号。"""
    n = [0]

    def bump(m):
        # 一张图会产生两处编号（图片 alt 与下方说明行），成对递增
        n[0] += 1
        return str((n[0] + 1) // 2)

    return re.sub(re.escape(NO), bump, text)


def inject_frames(body, frames, img_prefix):
    """把 {{FRAME:xxx.jpg}} 替换成 Markdown 图片 + 时间戳跳转链接。"""
    used = set()

    def render(f, no=None):
        rel = f"{img_prefix}/{f['file']}" if img_prefix else f["file"]
        cap = f["theme"] or "截图"
        # 编号先占位，等全文组装完再按实际出现顺序统一编号，
        # 否则"兜底补入"的图会带着靠后的编号插在前面，出现图 3 后面跟着图 9。
        # 前后各留空行，保证图片独占一段（模型常把占位符黏在段落末尾）。
        if f.get("url"):
            link = (f"<div align=\"center\">图 {NO} {cap} — "
                    f"<a href=\"{f['url']}\" target=\"_blank\" rel=\"noopener noreferrer\">▶ {f['timestamp']}</a></div>")
        else:
            link = f"<div align=\"center\">图 {NO} {cap} — ▶ {f['timestamp']}</div>"
        return f"\n\n![图 {NO} {cap}]({rel})\n\n{link}\n\n"

    order = {f["file"]: f for f in frames}
    counter = [0]

    def repl(m):
        fname = m.group(1).strip()
        f = order.get(fname)
        if not f or fname in used:
            return ""
        used.add(fname)
        counter[0] += 1
        return render(f)

    # 小模型几乎不会严格照抄 {{FRAME:x}}，实测出现过 【FRAME:x】、[FRAME:x]、
    # （{{FRAME:x}}）等各种变体。这里用宽松匹配兜住所有括号形式，
    # 否则占位符会以纯文本形式残留在正文里。
    body = FRAME_RE.sub(repl, body)

    missing = [f for f in frames if f["file"] not in used]
    if not missing:
        return renumber(tidy(body))

    # 兜底：小模型经常无视占位符指令，导致整篇图文脱节。
    # 这里按截图时间戳在视频中的相对位置，把漏掉的图分配到正文对应小节末尾，
    # 而不是一股脑堆在文末——堆在文末会让"图文笔记"退化成"文字+图片附录"。
    placed = distribute_by_time(body, missing, render, counter)
    if placed is not None:
        return renumber(tidy(placed))

    body += "\n\n## 补充截图\n\n"
    for f in missing:
        body += render(f) + "\n"
    return renumber(tidy(body))


def tidy(text):
    """收拾插图后遗留的空括号与多余空行。"""
    text = re.sub(r"[（(]\s*[）)]", "", text)      # 空括号
    text = re.sub(r"\n{4,}", "\n\n\n", text)       # 过多空行
    return text


# 概要/总结类小节不适合插图，配图应落在讲具体内容的小节里
_SKIP_SECTION = re.compile(r"(概要|简介|导读|要点回顾|总结|小结|参考)")


def distribute_by_time(body, missing, render, counter):
    """
    按时间戳把截图分散到正文小节。成功返回新正文，无法分配时返回 None。
    """
    # 按 ## 标题切块：blocks[0] 是标题前的引言部分
    parts = re.split(r"(?m)^(##\s+.*)$", body)
    if len(parts) < 3:
        return None

    blocks = [{"head": None, "text": parts[0]}]
    for i in range(1, len(parts), 2):
        blocks.append({"head": parts[i], "text": parts[i + 1] if i + 1 < len(parts) else ""})

    # 可插图的小节下标
    slots = [i for i, b in enumerate(blocks)
             if b["head"] and not _SKIP_SECTION.search(b["head"])]
    if not slots:
        return None

    span = max((f.get("seconds") or 0) for f in missing) or 1
    buckets = {i: [] for i in slots}
    for f in missing:
        ratio = (f.get("seconds") or 0) / span
        idx = min(int(ratio * len(slots)), len(slots) - 1)
        buckets[slots[idx]].append(f)

    for i in slots:
        for f in buckets[i]:
            counter[0] += 1
            blocks[i]["text"] = blocks[i]["text"].rstrip() + "\n\n" + render(f, counter[0]) + "\n"

    out = blocks[0]["text"]
    for b in blocks[1:]:
        out += b["head"] + "\n" + b["text"]
    print(f"[md] 模型未插入占位符，已按时间戳把 {len(missing)} 张图自动分配到 {len(slots)} 个小节")
    return out


# ---------------------------------------------------------------- 主流程
def _load_dotenv():
    """独立运行时加载项目根目录 .env（流水线里由 run_pipeline 代劳，这里自愈）。"""
    f = Path(__file__).resolve().parent / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def main():
    _load_dotenv()
    ap = argparse.ArgumentParser(description="生成 Markdown 图文笔记")
    ap.add_argument("--bvid", required=True)
    ap.add_argument("--page", type=int, default=1)
    ap.add_argument("--source-url", default="",
                    help="原视频在线链接（如 B 站分享链接）。提供后时间戳链接用该链接+t=秒数跳转；"
                         "本地视频未提供时输出纯文本时间戳，不生成打开无内容的假链接")
    ap.add_argument("--title", default="")
    ap.add_argument("--final-dir", required=True)
    ap.add_argument("--origin-map", default=None)
    ap.add_argument("--extract-json", default=None)
    ap.add_argument("--scores-json", default=None)
    ap.add_argument("--subtitle", default=None)
    ap.add_argument("--interval", type=int, default=30,
                    help="fixed 模式抽帧间隔，用于无时间戳文件名的时间推算")
    ap.add_argument("--img-prefix", default="images",
                    help="Markdown 中图片的相对目录前缀")
    ap.add_argument("--output", required=True)
    ap.add_argument("--subject", default=None,
                    help="学科桶(tech/humanities/social_philosophy/general)，缺省自动分类")
    ap.add_argument("--audience", default=None,
                    choices=["professional", "informed", "beginner"],
                    help="目标受众水平，决定篇幅区间（缺省自动判断）")
    ap.add_argument("--desc", default="", help="视频简介，用于学科自动分类")
    ap.add_argument("--requirement", default="",
                    help="用户补充要求（来自待办补充说明），作为最高优先级写进提示词/简报")
    ap.add_argument("--context-file", default=None,
                    help="补充素材文本（如小红书作者正文/简介），融入提示词供参考")
    ap.add_argument("--source-label", default="",
                    help="来源标注（如「小红书 · @作者」），覆盖默认的 B站/本地视频 来源行")
    ap.add_argument("--source-link", default="",
                    help="来源页链接，仅用于笔记头部展示（不用于时间戳跳转）")
    ap.add_argument("--duration", type=float, default=0, help="视频时长(秒)，用于字数预算")
    ap.add_argument("--segment-minutes", type=int, default=25,
                    help="长视频切块生成：每段约多少分钟（<=1 关闭切块）")
    ap.add_argument("--max-segments", type=int, default=12,
                    help="长视频切块最大段数")
    ap.add_argument("--comment-enabled", type=int, default=0,
                    help="是否启用评论(1/0)，用于字数预算")
    ap.add_argument("--stat-view", type=float, default=0)
    ap.add_argument("--stat-like", type=float, default=0)
    ap.add_argument("--stat-favorite", type=float, default=0)
    ap.add_argument("--api-key", default=os.getenv("TEXT_API_KEY") or os.getenv("VISION_API_KEY", ""))
    ap.add_argument("--base-url", default=os.getenv("TEXT_BASE_URL")
                    or os.getenv("VISION_BASE_URL", "https://open.bigmodel.cn/api/paas/v4/"))
    ap.add_argument("--model", default=os.getenv("TEXT_MODEL", "glm-4-flash"))
    ap.add_argument("--emit-brief", action="store_true",
                    help="Agent 原生模式：导出笔记生成简报(_brief.md/_brief.json)后退出，"
                         "由宿主 Agent 自带模型按简报撰写笔记，不走外部 LLM（省 API Key/账单）")
    ap.add_argument("--mind-map", dest="mind_map", action="store_true", default=None,
                    help="同时生成思维脑图（Mermaid）。无截图时自动启用；"
                         "有截图时为图文+脑图并存模式（由 run_local_pipeline 自动判定传入）")
    ap.add_argument("--no-mind-map", dest="mind_map", action="store_false",
                    help="关闭脑图，只做纯截图图文笔记（无截图时忽略此开关，脑图是唯一视觉元素）")
    ap.add_argument("--comment-block", default=None,
                    help="可选：评论区格式化文本文件路径，写入简报供 Agent 参考")
    args = ap.parse_args()

    frames = load_frames(args.final_dir, args.origin_map, args.extract_json,
                         args.scores_json, args.interval, args.bvid, args.page,
                         args.source_url)
    print(f"[md] 载入 {len(frames)} 帧")

    # 脑图开关：无截图时脑图是唯一视觉元素，必须生成，忽略显式关闭
    mind_map = True if not frames else args.mind_map
    if mind_map:
        print("[md] 脑图模式：生成思维脑图"
              + ("（无截图，脑图为唯一视觉元素）" if not frames else "（图文 + 脑图并存）"))

    subtitle = load_subtitle(args.subtitle)
    print(f"[md] 字幕 {len(subtitle)} 字")
    requirement = (args.requirement or "").strip()
    if requirement:
        print(f"[md] 用户补充要求（最高优先级）：{requirement[:120]}")

    context = ""
    if args.context_file and Path(args.context_file).exists():
        context = Path(args.context_file).read_text(encoding="utf-8", errors="ignore").strip()
        if len(context) > 4000:
            context = context[:4000] + "\n...（后续内容省略）"
        print(f"[md] 补充素材 {len(context)} 字")

    title = args.title or args.bvid
    profile = {"subject": args.subject or "", "audience": args.audience or "",
               "reason": "命令行指定"}
    if not (args.subject and args.audience):
        auto = classify_profile(title, args.desc, subtitle[:800],
                                args.api_key, args.base_url, args.model)
        profile["subject"] = args.subject or auto.get("subject", "general")
        profile["audience"] = args.audience or auto.get("audience", "informed")
        profile["reason"] = auto.get("reason", "")
    subject = profile["subject"]
    audience = profile["audience"] or "informed"
    template = SUBJECT_TEMPLATES.get(subject) or SUBJECT_TEMPLATES.get("general")
    if not SUBJECT_TEMPLATES:  # note_subject 未导入时的降级模板
        template = {"role": "你是一名擅长做学习笔记的助手。",
                    "label": "通用",
                    "outline": ["内容概要", "核心内容", "核心要点回顾"],
                    "guidance": "用通俗语言讲清机制。"}
    # 篇幅只由「内容信息量 × 受众水平」决定：字幕 + 图中文字（截图 OCR），
    # 与时长/帧数/播放量无关
    evidence_chars = sum(len(f.get("content") or "") for f in frames)
    target_range = compute_note_budget(
        subtitle_chars=len(subtitle), audience=audience, subject=subject,
        evidence_chars=evidence_chars)
    print(f"[md] 学科：{subject}（{template.get('label')}）  "
          f"受众：{audience}（{AUDIENCE_LABELS.get(audience, audience)}）"
          f" 依据：{profile.get('reason') or '-'}")
    print(f"[md] 篇幅区间：{target_range[0]}–{target_range[1]} 字"
          f"（内容 {len(subtitle)} 字）")

    # 动态大纲：优先复用经验库 / 按本视频内容拟纲；不可用时保留四桶固定模板兜底
    template = resolve_template(
        template, title, args.desc, subtitle[:800], subject, audience, target_range,
        args.api_key, args.base_url, args.model)

    # 长视频切块：解析字幕时间戳（emit 模式也需要，用于分块简报）
    entries = parse_subtitle_entries(args.subtitle)
    segs = (split_segments(entries, args.duration, args.segment_minutes, args.max_segments)
            if (args.segment_minutes or 0) > 1 else [])

    # Agent 原生模式：导出简报，由宿主 Agent 自带模型撰写笔记（不走外部 LLM）
    if args.emit_brief:
        brief_md, brief_json = emit_brief(
            title=title, bvid=args.bvid, page=args.page, frames=frames,
            subtitle=subtitle, template=template, target_range=target_range,
            audience=audience, entries=entries, segs=segs, args=args,
            mind_map=mind_map, context=context, requirement=requirement)
        print(f"[brief] 已导出 Agent 原生模式简报：{brief_md}")
        print(f"[brief] 请宿主 Agent 按简报撰写 {args.output}，再运行 "
              f"`python md2pdf.py --input {args.output}`")
        return

    if not args.api_key:
        print("[error] 缺少 API Key（设置 TEXT_API_KEY 或 VISION_API_KEY；"
              "或改用 --emit-brief 交给宿主 Agent 模型）", file=sys.stderr)
        sys.exit(1)

    if len(segs) > 1:
        print(f"[md] 长视频切块模式：{len(segs)} 段（每段约 {args.segment_minutes} 分钟）")
        body = generate_chunked(title, entries, frames, segs, template, target_range,
                                args.api_key, args.base_url, args.model, args.img_prefix,
                                mind_map=mind_map, context=context, audience=audience,
                                requirement=requirement)
    else:
        prompt = build_prompt(
            title,
            build_frames_desc(frames) if frames else "",
            subtitle or "（无字幕，请仅依据截图信息撰写）",
            template, target_range, has_frames=bool(frames), mind_map=mind_map,
            context=context, audience=audience, requirement=requirement)
        print(f"[md] 调用 {args.model} 生成正文 ...")
        body = strip_code_fence(call_llm(prompt, args.api_key, args.base_url, args.model))
        if frames:
            body = inject_frames(body, frames, args.img_prefix)

    # 字数落差校验：弱模型常只输出 1-1.5k 字就停（finish_reason=stop），
    # 此时不是流水线删内容，而是模型输出能力不足，提示宿主 Agent 询问用户是否换模型。
    # 判定改为「目标字数的 80%」：目标已随字幕信息量增长，低于 80% 就说明内容被
    # 过度压缩（旧逻辑把阈值封顶在 4000 字，导致 1.5 小时课程写成 3k 字也不告警）。
    body_chars = len(re.sub(r"\s", "", re.sub(r"```.*?```", "", body, flags=re.DOTALL)))
    sub_chars = len(re.sub(r"\s", "", subtitle or ""))
    lo, hi = target_range
    if body_chars < lo:
        print(f"[warn] 正文仅约 {body_chars} 字（字幕 {sub_chars} 字，参考区间 {lo}–{hi} 字），"
              f"低于区间下限，疑似 {args.model} 输出能力不足或有内容被压缩")
        print("[warn] 建议：① 询问用户是否切换到更强的 TEXT_MODEL；"
              "② 或加 --emit-brief 由宿主 Agent 撰写笔记（无需外部 Key）")
    elif body_chars > hi * 1.15:
        print(f"[warn] 正文约 {body_chars} 字，明显超出参考区间 {lo}–{hi} 字，"
              "疑似重复或注水，建议压缩而非继续扩写")

    n_frames = len(frames)
    label = args.source_label or ""
    if n_frames == 0:
        if label:
            src = f"[{label}]({args.source_link})" if args.source_link else label
        else:
            src = "本地视频" if _is_local_bvid(args.bvid) else args.bvid
        kind = "脑图笔记（无截图）" if mind_map else "纯文字笔记（无截图）"
        header = (f"# {title}\n\n"
                  f"> 来源：{src} · {kind}\n\n---\n\n")
    else:
        if label:
            src = f"[{label}]({args.source_link})" if args.source_link else label
            src_line = f"> 来源：{src} · 共 {n_frames} 张图解"
        elif args.source_url:
            src_line = f"> 来源：[{args.bvid}]({args.source_url}) · P{args.page} · 共 {n_frames} 张图解"
        elif _is_local_bvid(args.bvid):
            src_line = f"> 来源：本地视频 · P{args.page} · 共 {n_frames} 张图解"
        else:
            src_line = (f"> 来源：[{args.bvid}]"
                        f"(https://www.bilibili.com/video/{args.bvid}/?p={args.page})"
                        f" · P{args.page} · 共 {n_frames} 张图解")
        header = f"# {title}\n\n{src_line}\n\n---\n\n"

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(header + body + "\n", encoding="utf-8")
    print(f"[done] 笔记已生成: {out}")

    # 同步导出帧清单，供后续 PDF/入库使用
    meta = out.with_suffix(".frames.json")
    json.dump(frames, open(meta, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[done] 帧清单: {meta}")


if __name__ == "__main__":
    main()
