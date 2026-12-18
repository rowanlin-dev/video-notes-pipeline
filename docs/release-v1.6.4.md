## 修复：B 站风控反向 412 导致 Step 1 直接失败

### 症状

跑任何 B 站视频都会在第一步挂掉：

```
json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)
[fail] 步骤失败：Step 1/7  [P1] 抽帧 + 下载官方AI字幕 (exit 1)
```

### 根因

B 站风控策略在 2026-12 发生**反向变化**：

| 请求头 | 结果 |
|:--|:--|
| `curl` + `User-Agent: Mozilla/5.0` | **412 HTML** |
| `curl` 不带任何 UA | **正常返回 JSON** |
| `yt-dlp`（自带浏览器 UA） | 412（无法作为兜底） |

旧实现的 `_http_get_json()` 在 urllib 被 412 后会退到 curl，但把 `headers` 原样转发成
`-H "User-Agent: Mozilla/5.0"`，于是 curl 同样 412 → 拿回 HTML → `json.loads` 崩溃。

### 修复

`scripts/extract_frames.py::_http_get_json()`

curl 兜底改为按头组合逐个尝试：先原头 → 返回非 JSON 则去掉 `User-Agent` 重试一次。
无 UA 头时只尝试一次，行为与旧版完全一致。全部失败才抛出，错误信息带上各头组合与响应片段。

### 验证

- `get_video_info('BV1gaCJzNEZH')` 正常返回 bvid / title / duration / pages
- 完整流水线 7 步全过，产出 MD + PDF
- 三种头组合（带 UA / 无 UA / 直接调用）均通过
- 无 UA 调用方不会产生额外请求

### 顺带

- `pyproject.toml` 的 version 停留在 1.6.2（v1.6.3 发版漏改），本次补为 1.6.4

### 已知遗留

`upos-*-mirrorakam.akamaized.net` 的 dash 分片对部分出口 IP 返回 403/567（签名齐全且未过期，
属 CDN 侧 IP 拒绝）。当前可行路径是 `fnval=1&platform=html5` 的 mp4 直链。
是否把「dash 失败自动退回 html5 mp4 直链」写进 `download_video()` 待评估。
