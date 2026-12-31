#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""动态大纲 + 经验库（本地扩展，不在 update_skill.py 的 UPSTREAM_FILES 内）。

设计来源：用户此前设定「判为大纲模板库之外时，由 LLM 根据视频内容生成大纲，
并收进经验供下次参考」。四桶固定模板保留为兜底；本模块优先按内容拟纲并复用经验。
"""
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from note_subject import _chat, _extract_json
except Exception:
    _chat = None
    _extract_json = None

ROOT = Path(__file__).resolve().parent.parent
STORE = Path(os.getenv("OUTLINE_STORE") or (ROOT / "local" / "outline_experience.json"))
MAX_ENTRIES = 100
STOP = {"这个", "那个", "如何", "什么", "为什么", "一个", "我们", "你们", "他们",
        "可以", "就是", "以及", "但是", "因为", "所以", "如果", "已经", "还是",
        "这些", "那些", "视频", "教程", "介绍", "分享", "关于", "内容", "一下"}


def keywords(text, limit=40):
    """抽标题/简介里的检索词：英文单词 + 中文 2–4 字片段（去重、去停用词）。"""
    text = (text or "").lower()
    out = []
    for w in re.findall(r"[a-z]{2,}|[a-z0-9]*[a-z][a-z0-9]*", text):
        if w not in out:
            out.append(w)
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", text):
        for n in (4, 3, 2):
            for i in range(len(chunk) - n + 1):
                w = chunk[i:i + n]
                if w not in STOP and w not in out:
                    out.append(w)
        if len(out) >= limit:
            break
    return out[:limit]


def _load():
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save(entries):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STORE)


def match_score(entry_kw, cand_kw, title_kw):
    """标题重合词加权 2 倍，避免「服务器」「视频」这类泛词误命中。"""
    common = set(entry_kw) & set(cand_kw)
    title_hit = len(common & set(title_kw))
    return len(common) + title_hit * 2, title_hit


def _lookup(title_kw, cand_kw):
    entries = _load()
    best, best_score = None, 0
    title_kw = set(title_kw)
    for entry in entries:
        ek = entry.get("keywords") or []
        score, title_hit = match_score(ek, cand_kw, title_kw)
        # 至少 2 个标题词重合、且含一个长度 ≥3 的中文实词，避免「12/月/服务」这类碎片跨主题误命中
        strong = any(len(w) >= 3 and "\u4e00" <= w[0] <= "\u9fff" for w in (set(ek) & title_kw))
        if title_hit >= 2 and strong and score >= 10 and score > best_score:
            best, best_score = entry, score
    if best is None:
        return None
    best["hits"] = int(best.get("hits") or 0) + 1
    best["lastHitAt"] = int(time.time())
    _save(entries)
    return best


def propose(title, desc="", subtitle_excerpt="", subject="general", audience="informed",
            target_range=(1200, 2400), api_key="", base_url="", model="", timeout=60):
    """返回 {outline, guidance, source, reason, keywords}；无经验且模型不可用时返回 None（走固定模板）。"""
    title_kw = keywords(title)
    cand_kw = keywords(f"{title} {desc[:300]} {subtitle_excerpt[:400]}")
    hit = _lookup(title_kw, cand_kw)
    if hit:
        return {**hit, "source": "经验库", "reason": "复用相似主题的大纲"}

    if not api_key or _chat is None:
        return None
    sys_p = (
        "你是视频笔记的大纲设计者。阅读标题、简介与字幕片段，为这一条内容拟定最贴切的章节大纲。\n"
        "原则：按内容自身的逻辑命名章节，最多 8 节，不要给章节编号，不要套用技术课程/人文访谈等固定模板；"
        "若内容是选购、横评、商品或方案对比，就围绕「结论、选前规则、分档/分型号横评、避坑、决策清单」组织；"
        "若是教程、原理、观点或叙事，按其实体与推进顺序拟纲。\n"
        "只返回 JSON：{\"outline\":[\"小节名\",...],\"guidance\":\"一句话写作侧重\"}，不要其他内容。"
    )
    user_p = (f"标题：《{title}》\n简介：{(desc or '')[:300]}\n"
              f"字幕片段：{(subtitle_excerpt or '')[:800]}\n"
              f"参考学科：{subject}｜受众：{audience}｜篇幅参考：{target_range[0]}–{target_range[1]} 字")
    try:
        data = _extract_json(_chat(
            [{"role": "system", "content": sys_p}, {"role": "user", "content": user_p}],
            api_key, base_url, model, timeout))
    except Exception as e:
        print(f"[warn] 动态拟纲调用失败，沿用固定模板：{e}", file=sys.stderr)
        return None

    if not isinstance(data, dict):
        print("[warn] 动态拟纲没返回可用结果，沿用固定模板", file=sys.stderr)
        return None
    outline = [re.sub(r"^(?:章节\s*\d+[:：、.\s]*|\d+[.、:：]\s*)", "", str(x).strip()).strip()
               for x in (data.get("outline") or []) if str(x).strip()]
    guidance = re.sub(r"^一句话写作侧重[:：]\s*", "", str(data.get("guidance") or "").strip())
    if not (3 <= len(outline) <= 12) or not guidance:
        print(f"[warn] 动态拟纲结果不符合要求（{len(outline)} 节），沿用固定模板", file=sys.stderr)
        return None
    entry = {
        "keywords": title_kw[:20], "title": title, "subject": subject,
        "outline": outline, "guidance": guidance, "hits": 0,
        "createdAt": int(time.time()), "lastHitAt": int(time.time()),
    }
    entries = _load()
    entries.append(entry)
    entries.sort(key=lambda e: (int(e.get("hits") or 0), int(e.get("lastHitAt") or 0)))
    _save(entries[-MAX_ENTRIES:])
    return {**entry, "source": "动态拟纲", "reason": "按视频内容拟定"}


def resolve_template(template, title, desc="", subtitle_excerpt="", subject="general",
                     audience="informed", target_range=(1200, 2400),
                     api_key="", base_url="", model="", timeout=60):
    """有经验或拟纲成功就用它，否则原样返回固定模板。"""
    proposed = propose(title, desc, subtitle_excerpt, subject, audience, target_range,
                       api_key, base_url, model, timeout)
    if not proposed:
        print(f"[md] 大纲来源：固定模板（{subject}）")
        return template
    print(f"[md] 大纲来源：{proposed['source']}（{len(proposed['outline'])} 节）")
    return {
        **template,
        "outline": proposed["outline"],
        "guidance": proposed["guidance"] or template.get("guidance", ""),
        "label": f"{template.get('label', '通用')} · 动态大纲",
    }


def _selftest():
    import tempfile
    global STORE
    tmp = Path(tempfile.mkdtemp(prefix="outline-ext-"))
    STORE = tmp / "experience.json"
    try:
        a = keywords("【26年12月云服务器选购指南】超详细性价比横评")
        assert "云服务器" in a and "选购" in a, a
        entry = {"keywords": a, "title": "云服务器选购指南",
                 "outline": ["结论速览", "档位横评", "决策清单"], "guidance": "保留具体厂商与价格", "hits": 0}
        _save([entry])
        hit = _lookup(keywords("云服务器选购指南"), keywords("26年12月云服务器选购指南 性价比横评"))
        assert hit is not None and hit["outline"][0] == "结论速览"
        assert _load()[0]["hits"] == 1
        score, title_hit = match_score(keywords("视频教程"), keywords("云服务器选购指南"), keywords("云服务器选购指南"))
        assert title_hit == 0, "泛词不该命中"
        other_title = "周五继续领鸡蛋｜圣诞+年底清仓！ZCode抢1亿+Kimi K3.2 Flash免费！15个AI福利汇总"
        assert _lookup(keywords(other_title), keywords(other_title)) is None, "不同主题不该误命中经验库"
        assert _lookup(keywords("26年12月云服务器选购指南"), keywords("26年12月云服务器选购指南 横评")) is not None, "同主题应命中"
        assert propose("全新主题", api_key="") is None
        print("outline_ext selftest PASS")
    finally:
        for p in tmp.glob("*"):
            p.unlink()
        tmp.rmdir()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
