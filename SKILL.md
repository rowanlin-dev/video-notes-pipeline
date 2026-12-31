---
name: video-notes-pipeline
version: 1.7.0
description: "从 B 站 / 小红书 / 本地视频一键生成带截图、可点击时间戳的 Markdown + PDF 图文笔记，可选归档进 ima 知识库。下载视频+字幕→场景检测抽帧→OCR去重→AI视觉打分→自动精选→提取图中内容→融合生成 MD/PDF→(可选)入 ima。"
tags: [bilibili, xiaohongshu, video, notes, OCR, vision, subtitles, markdown, pdf, ima, local]
triggers:
  - bilibili视频笔记
  - 视频笔记
  - 从视频做笔记
  - video notes
  - 把b站视频做成笔记
  - 小红书视频笔记
  - 小红书链接
  - xhs
  - 本地视频笔记
  - 本机视频
  - 视频文件
  - 本地视频
---

# Bilibili / 小红书 Video Notes

从 B 站教育/讲课视频、小红书视频笔记、本地视频文件一键生成带截图、可点击时间戳的 **Markdown + PDF** 图文笔记，可选择性一键归档进 ima 知识库。

> 全流程模型免费档即可跑（智谱 GLM-4V-Flash 识图 / deepseek-chat 写正文）。

## 工作流程

由 `run_pipeline.py` 串起七步（失败可用 `--from-step` 断点续跑）：

1. 下载视频 + 官方 AI 字幕（`scripts/extract_frames.py`）
2. OCR 预筛 + 感知哈希去重（`scripts/smart_select.py`）
3. 多模态视觉打分（`scripts/score_frames_concurrent.py --mode score`）
4. 按分数 + 主题多样性**自动精选**（`auto_select.py`，无需人工挑选）
5. 图内文字/公式/流程提取（`score_frames_concurrent.py --mode extract`）
6. 融合字幕生成 **Markdown + PDF**（`md_note.py` / `md2pdf.py`）
7. （可选）上传到 ima 知识库（`to_ima.py`）

## 耗时预估（v1.0.2 新增）

**开始处理前先告知用户预估耗时**，避免用户干等。经验公式（2026-08 实测四个样本拟合）：

> **处理耗时 ≈ 5 + 0.56 × 视频分钟数**（分钟；下限约 6 分钟）

| 视频时长 | 预估处理耗时 | 主要时间去向 |
|---------|-------------|-------------|
| ≤5 分钟 | 约 6-8 分钟 | 固定开销为主（下载/抽帧/笔记/PDF/入库） |
| 10 分钟 | 约 10-12 分钟 | 下载 ~1min + ASR 转写 + 抽帧打分 |
| 20 分钟 | 约 15-18 分钟 | 随视频时长线性增长 |
| 30 分钟 | 约 20-25 分钟 | ASR 转写是大头（约 0.5-0.7×音频时长） |
| 60 分钟 | 约 35-40 分钟 | 建议 `--segment-minutes 25` 切块 |

**估算口径**：端到端 = 下载（dash 流,1-2 分钟）+ ASR 语音转文字（faster-whisper small CPU 约 0.5-0.7×音频时长）+ 抽帧打分 + 笔记生成 + PDF + 入库。流水线日志 `[pipeline] 全部完成，总耗时 Xs` 可回填校准。小红书 / 本地视频同样适用（下载与 ASR 是主要变量）。

**实测样本**：BV1B9TC66EHH（3.6 分钟）→ 约 6 分钟；BV1Wr1uBLEj5（10 分钟）→ 约 12 分钟；BV13z6JYJEd4（33 分钟）→ 约 23 分钟；BV1n7uj6MEyo（8 分钟）→ 约 9 分钟。

## ★ 硬性约束：永远不要「裁剪画面」去字幕

> 截图时若字幕挡住了 PPT 内容，**绝对不能用 ffmpeg `crop` 把画面底部（或任何区域）裁掉来「去掉字幕」**。
> 原因：① 字幕位置不固定，写死的 crop 区域迟早裁错；② PPT 是全屏，内容也在被裁区域里，一裁就把正文切掉，比字幕遮挡更严重。

正确两条路（都不裁切）：
- **A. 截图落在「字幕空挡」**：用带时间戳的字幕（官方或 ASR 都带 `from/to`）把截图时刻挪到两句字幕都不在屏上的空挡。
- **B. 无空挡就接受遮挡**：直接在 PPT 页代表时刻全帧截图，字幕挡住就挡吧——比裁掉内容好。

烧录硬字幕 PPT 视频用 `--slidegap`：把场景阈值从 0.04 提到 ~0.1，字幕闪变分值都 <0.1、真实翻页 ≥0.1，得到干净「一页一帧」，全程无 crop。连续旁白视频字幕首尾相接几乎无空挡时，按 B 接受遮挡即可。

## 抽帧模式（`--mode scene` / `--mode fixed`）

`--mode` 控制 Step 1 的抽帧策略，默认 `scene`：

- **`scene`（默认）**：场景切换检测，把画面连续变化合并成关键帧，适合课件 / PPT / 大部分教学视频。
- **`fixed`**：固定间隔抽帧（每 `--interval N` 秒一张，抽到 `fixed/` 目录），跳过场景检测。适合：
  - 纯口播 / 画面几乎不变的视频（scene 会把全程合并成 1 帧，丢失内容）
  - 想要可预测的均匀帧（如每 20 秒一张）
  - 操作类 / 实操类视频想保证每个步骤段都有代表帧

```bash
# 课件/PPT 类（默认 scene 即可）
python run_pipeline.py BV1xx411c7mD --mode fixed --interval 20
```

## 话术定点抽帧

短视屏里出现「比如这样」「像这样」「像这种」「截图发给 AI」「放慢看」等话术时，画面往往贴了图、文本或演示，而口播/字幕承载不了这些内容；场景检测与固定间隔都可能错过。现在抽帧会自动补一批话术帧：

- **强提示（截图类）**：截图 / 截图发给 / 截个图 / 如图 / 看图 / 看这张 / 这张图 / 放慢看 → 命中即抽帧；
- **举例类**：比如这样 / 像这样 / 像这种 / 长这样 / 比如这个 / 比如这里 / 比方说 / 看这里 / 就这样 → 命中即抽帧，优先级低于截图类；
- **弱提示（泛词）**：比如 → 必须后接 ≥0.8s 停顿或句末才抽帧，避免滥用误报；
- 每视频最多 8 张（`CUE_MAX_FRAMES`），命中点 1 秒内合并；
- 输出 `scene/cue_*.jpg` 与 `cue_frames.json`（记录命中词、时间、原句）；
- 精选阶段强制保留话术帧，不因低分/相似度被淘汰。

配置（`.env`）：

```ini
# 不填用内置词表；填了整表替换并按强提示处理
CUE_KEYWORDS=截图发给,比如这样,像这种,放慢看
CUE_GAP_SECONDS=0.8
CUE_MAX_FRAMES=8
```

> 话术帧只用于补画面，不改变“抽帧禁止裁剪画面”的硬约束。`--mode fixed` 下不额外抽话术帧（固定间隔本身已覆盖均匀分布）。

## 时间戳跳转到原视频（`--source-url`）

笔记里每张图的时间戳默认是纯文本（如 `12:34`）。提供原视频链接后，时间戳会变成可点击链接，点一下在新标签页跳到对应时间点：

- B 站视频：链接自动拼成 `https://www.bilibili.com/video/<BV>?t=<秒>`（`?` 后接分 P 用 `&p=N`）
- 通用链接：拼成 `<URL>#t=<秒>`（支持本地 / 任意平台视频）

```bash
# B 站：加 --source-url 让时间戳可跳转
python run_pipeline.py BV1xx411c7mD --source-url "https://www.bilibili.com/video/BV1xx411c7mD"

# 本地视频：同样支持（跳转到本地文件对应的时间点）
python run_local_pipeline.py --video /path/to/video.mp4 --source-url "https://www.bilibili.com/video/BVxxxx"
```

> **重要**：本地视频**不提供** `--source-url` 时，不再生成打不开的假 B 站链接，只输出纯文本时间戳（避免读者点链接 404）。

**存量笔记回填**：已生成的 `.md` 时间戳可用 `scripts/fix_bili_timestamps.py` 批量转成可点击链接（支持图注单点 / 标题区间 / 时间节点行 / 表格时间段四种格式，已转换的不会重复处理）：

```bash
# 给某篇笔记的第 N 分P 回填 B 站跳转链接
python scripts/fix_bili_timestamps.py runs/BV1xx411c7mD_p1/output/标题.md 1 --bvid BV1xx411c7mD
```

## 安装（首次 / 跨平台，国内镜像兜底）

无论 Windows / macOS / Linux，**是否挂 VPN 都能装**：AI 先探测系统与网络，直连不稳就自动切国内镜像，有代理则直连更快。

```bash
# 1) 克隆（优先直连，失败再逐级换镜像）
git clone https://github.com/rowanlin-dev/video-notes-pipeline.git
#   git clone https://ghproxy.net/https://github.com/rowanlin-dev/video-notes-pipeline.git
#   git clone https://gitclone.com/github.com/rowanlin-dev/video-notes-pipeline.git
#   注意：mirror.ghproxy.com 常返回 502，不要作为首选。

# 2) 装依赖（国内镜像；pip 26.x 对清华源可能 403，阿里云源对 25.x/26.x 都可用）
pip config set global.index-url https://mirrors.aliyun.com/pypi/simple
#   备选：pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple
pip install -r scripts/requirements.txt

# 3) ffmpeg（抽帧必需，不依赖 chocolatey）
#    Windows：下便携版解压到 C:\ffmpeg，pipeline 自动识别 C:\ffmpeg\bin；或 winget install -e --id Gyan.FFmpeg
#    macOS：brew install ffmpeg   |   Ubuntu/Debian：sudo apt-get install ffmpeg

# 4) 安装自检（必做，不要跳过）
python scripts/doctor.py
#    会做「1 秒音频 → 解码 → 真实转写」的端到端冒烟；
#    只验证 import / --help 是抓不到 av 与 faster-whisper 的破坏性变更的。
#    加 --live 可顺带校验 API Key 与 B站 SESSDATA 是否真的可用。

# 5) 注册为用户级 skill（必做，否则对话里说触发词不会命中）
python scripts/install_skill.py
#    自动链接到 ~/.workbuddy/skills/video-notes-pipeline（WorkBuddy）
#            与 ~/.claude/skills/video-notes-pipeline（Claude Code）
#    Windows 用目录联接 Junction、macOS/Linux 用 symlink，仓库更新后无需重新注册；
#    其他 Agent 用 --dest <skills 目录>，不支持链接的环境加 --copy。
#    注册后重启 Agent，使技能列表重新扫描。
```

> **为什么必须有第 4 步**：曾出现过「依赖全装好、import 全通过、`WhisperModel(...)` 能构造、CLI `--help` 正常」，但一跑视频就崩的情况——PyAV 15+ 移除了 `av.open(..., metadata_errors=...)`，而 faster-whisper ≤1.2.x 仍在传。静态检查完全测不到，只有真实转写才会触发。`doctor.py` 把这一环变成安装验收的硬指标，并会打印当前走的是 av 原生解码还是 ffmpeg 兜底。

> **依赖版本策略**：`requirements.txt` 只写下界、不把 `av` 钉死到某个旧版本。`scripts/audio_compat.py` 会在运行时自动选择解码路径（旧 av 走原生、新 av 走 ffmpeg），因此任意 av 版本都能跑；强行降级旧版反而可能在部分平台 / Python 版本上没有预编译 wheel、只能源码编译。

> 🪟 **Windows 不想敲命令**：直接双击仓库里的 `setup_windows.bat`，自动装 Python、拉仓库、切镜像、装 ffmpeg、预下载 ASR 模型，全程走国内源、零手动；装完同样建议跑一次 `doctor.py`。

> ASR 模型（官方字幕不可用时自动兜底，国内用镜像）：
> `HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 hf download Systran/faster-whisper-small --local-dir models/faster-whisper-small`
> 注意：`huggingface-hub` 2.x 已移除 `huggingface-cli`，命令是 `hf download`。

## 配置

```bash
cp .env.example .env
```

编辑 `.env` 至少填 `VISION_API_KEY`（识图用）。写正文用独立的 `TEXT_*`：

```ini
VISION_API_KEY=你的智谱API_Key
VISION_BASE_URL=https://open.bigmodel.cn/api/paas/v4/
VISION_MODEL=glm-4v-flash

TEXT_API_KEY=
TEXT_BASE_URL=https://open.bigmodel.cn/api/paas/v4/
TEXT_MODEL=glm-4-flash
```

支持任意 OpenAI 兼容多模态 API（智谱、通义千问、硅基流动、本地 vLLM 等）。

配置 B 站 Cookie（强烈建议，否则基本拿不到官方 AI 字幕）：

```bash
cp bilibili_cookies.txt.example bilibili_cookies.txt
# 填入 SESSDATA
```

## 换写正文的模型：本机配置页（Generate UI）

用户说「笔记太短 / 换个模型 / 哪个模型合适 / 帮我换模型」时，**不要让用户手改 `.env`**，直接启动本机配置页并把地址给用户：

```bash
python ui/model_config.py            # 起服务并自动打开浏览器；终端打印 http://127.0.0.1:<端口>/
python ui/model_config.py --no-open  # 只打印地址（无浏览器 / 让宿主转给用户打开）
```

- 页面读当前 `TEXT_MODEL` 与 `TEXT_BASE_URL` 的平台判断结果，**不回显 Key**；智谱同平台预设（同 Key 只换模型名）：`glm-5.3-flash`（推荐 · 0.8 / 2.8 元每百万 tokens）、`glm-4.7-flash`（免费先试）、`glm-4.7-flashx`（备选）、`glm-5.4`（旗舰）。
- 点选 → 二次确认 → 只改 `.env` 的 `TEXT_MODEL` 一行（先备份到 `.skill_backup/model-config/`，再原子替换），下一条视频任务生效；「关闭配置服务」按钮或 Ctrl+C 退出。
- **宿主无关**：单文件 HTML + Python 标准库，只监听 `127.0.0.1`、每次启动随机 token；不依赖 MCP Apps / 宿主内嵌渲染。任何 Agent 只要能执行命令，就把打印出的链接交给用户用浏览器打开。
- 模型选型与费用由人在页面确认（AI 不代选、不代写 `.env`）。当前端点不是 `open.bigmodel.cn` 时页面只读并提示手动改；旧模型不在预设里时页面切不回去，回滚用备份文件。
- 自检（只碰临时副本）：`python ui/selftest.py`。

## 自动更新（端点）

已经把本 skill 下载到本地的「端点」（任意 AI 工具 / 机器），可以让它**自动检查 GitHub 是否有更新并安全刷新**，且**不影响端点的本地优化**。

机制：仓库根目录带 `version.txt` 与 `update_skill.py`。`update_skill.py` 只刷新白名单内的「上游核心文件」（`SKILL.md` / `README.md` / `scripts/*.py` 等），**永远不碰**本地优化文件（`.env`、`bilibili_cookies.txt`、`user_config*`、`*.local.*`、`local_overrides*`、`.skill_backup/`）。覆盖前会把旧文件备份到 `.skill_backup/<时间戳>/`，可随时回滚。国内网络会自动走 `raw.githubusercontent.com` → `ghproxy.net` 镜像兜底。

```bash
# 端点应在「每次会话开始 / 加载本 skill 时」自动执行下面这条（无网则仅警告，不阻断正常使用）
python update_skill.py --auto      # 仅当 GitHub 版本 > 本地才备份并刷新上游文件；本地已最新则什么都不做
python update_skill.py --check     # 只报告是否有更新，不修改任何文件（适合先观望）
```

**怎么做到「加载即触发」**（取决于端点工具是否支持生命周期钩子）：
- 支持 `onLoad` / 前置钩子的工具：把 `python <本skill目录>/update_skill.py --auto` 挂到 skill 加载事件上，会话一开始就静默保新。
- 不支持钩子的工具：在系统提示 / 每次对话开头加一句「先运行 `python update_skill.py --auto` 检查并更新本 skill」，AI 会替你执行。
- 该命令是**幂等且安全的**：远程版本不高于本地时直接跳过；网络不可达时仅打印警告并退出，绝不抛错中断你的正常流程；只有白名单内的上游文件会被刷新，本地优化原样保留。

> **端点本地优化放哪？** 把你的个性化配置 / 微调写进 `.env`、`user_config.md`、`SKILL.local.md` 或任意 `*.local.*` 文件——这些都在 `.gitignore` 与更新器保护名单里，自动更新绝不会覆盖或删除它们。不要直接改 `SKILL.md` 本体来存本地偏好，否则下次更新会被上游版覆盖。

## 使用方法

### B 站视频

当用户提供 B 站视频链接并要求做笔记时，直接用 `run_pipeline.py` 一键跑。用户也可只说自然语言（如「帮我总结视频 BVXXXXXX」「这视频有点长，可以选用超出默认上限的截图进笔记」「帮我总结视频 BVXXXXXX 并入库 ima」），由 AI 映射到下方命令，无需记参数。

```bash
# 单 P / 默认当前 P
python run_pipeline.py BV1xx411c7mD

# 课件/PPT 类（默认 scene 场景检测即可）
python run_pipeline.py BV1xx411c7mD --mode fixed --interval 20

# 烧录字幕的 PPT 视频（字幕合成在画面里、无独立字幕轨）：用 slidegap 抽帧，避开字幕遮挡、不裁剪
python run_pipeline.py BV1xx411c7mD --slidegap

# 操作类视频（PS/剪辑/代码实操）：画面频繁小幅变化，
# 阈值更低更敏感、合并窗口更短，避免相邻步骤被合并
python run_pipeline.py BV1hD42137sx --threshold 0.02 --merge-gap 1.5

# 访谈/口播类：只下字幕不抽帧，生成纯文字笔记
python run_pipeline.py BV1zNoVB1EWb --no-video

# 长视频：切块生成（默认每段约 25 分钟，最多 12 段）
python run_pipeline.py BV1xx411c7mD --segment-minutes 25 --max-segments 12

# 社会/哲学类顺带抓评论区（学习类价值低，默认 off）
python run_pipeline.py BV1xx411c7mD --comments top

# 多 P：转全部 / 指定分P列表
python run_pipeline.py BV1xx411c7mD --pages all
python run_pipeline.py BV1xx411c7mD --pages 1,3,5

# 断点续跑（从某步开始）
python run_pipeline.py BV1xx411c7mD --from-step 3

# 生成后归档进 ima 知识库
python run_pipeline.py BV1xx411c7mD --kb-id <知识库ID>
python run_pipeline.py BV1xx411c7mD --route          # 按内容自动归档到主题文件夹
```

输出在 `runs/<BV>_p<N>/output/`：`*.md`（笔记）、`*.pdf`（供知识库入库）、`images/`（配图）。每分P 含 `result.json` 汇总。

### 本地视频

当用户提供本地视频文件并要求做笔记时，用 `run_local_pipeline.py` 一键跑。用户也可说自然语言（如「帮我总结这个视频文件」「总结一下桌面上这个视频」），由 AI 映射到下方命令。

```bash
# 基础用法：指定本地视频路径
python run_local_pipeline.py --video /path/to/video.mp4

# 自定义标题
python run_local_pipeline.py --video /path/to/video.mp4 --title "自定义标题"

# 长视频切块（每段约 25 分钟）
python run_local_pipeline.py --video /path/to/video.mp4 --segment-minutes 25

# 生成后归档进 ima 知识库（需配置 .env IMA_KB_ID）
python run_local_pipeline.py --video /path/to/video.mp4
```

**本地视频流水线流程**：提取音频 → ASR 语音转文字（faster-whisper）→ 定时抽帧 → OCR 预筛 + 哈希去重 → 视觉打分 → 自动精选 → 提取图中文字 → 生成 MD + PDF →（可选）入 ima。

**与 B 站视频的差异**：
- 不需要 B 站 Cookie 和网络连接
- 字幕通过本地 ASR（faster-whisper）生成，无需官方字幕
- 默认禁用自进化黑名单（`LEARNED_TRASH_FILE=""`），避免跨视频误杀
- 哈希去重阈值默认 20（`HASH_THRESHOLD=20`），保留更多帧
- 输出在 `runs/local_<标题>_p1/output/` 下

**依赖**：需要额外安装 `pip install av`（PyAV 用于抽帧），ASR 模型见上方「常见坑与对策 §2」。

### 小红书视频

当用户给出小红书**视频**笔记链接（`/explore/<id>`、`/discovery/item/<id>` 或 `xhslink.com` 短链）并要求做笔记时，用 `run_xhs_pipeline.py` 一键跑。用户说自然语言（如「帮我把这个小红书视频做成笔记」）时由 AI 映射到下方命令。

```bash
# 基础用法：视频链接（带 xsec_token 的分享链接最稳）
python run_xhs_pipeline.py "https://www.xiaohongshu.com/explore/6a634eeb000000001d023323?xsec_token=..."

# 短链 / 自定义标题 / 指定抽帧间隔
python run_xhs_pipeline.py "https://xhslink.com/xxx" --title "自定义标题" --interval 8

# Agent 原生模式（导出简报后由宿主 Agent 写笔记）
python run_xhs_pipeline.py "<链接>" --emit-brief

# 只下载视频 / 只解析作品信息（不做笔记）
python scripts/xhs_download.py --url "<链接>"
python scripts/xhs_download.py --url "<链接>" --meta-only
```

**流程**：解析笔记页内嵌的 `window.__INITIAL_STATE__`（无需签名接口）→ 提取标题/作者正文/标签 → 选最高分辨率视频流并校验有音轨 → 下载 `runs/xhs_<作品ID>_p1/xhs_video.mp4` → **复用本地视频流水线**（ASR + 抽帧 + OCR 去重 + 视觉打分 + 精选 + 笔记 + PDF）。

**与 B 站 / 本地视频的差异**：
- 无官方字幕，必须走本地 ASR
- 作者正文（`desc`）会写成 `xhs_caption.txt` 作为补充素材融入提示词，与字幕交叉参考
- 笔记头部来源写成 `小红书 · @作者` 并链接到作品页；**图片时间戳是纯文本**（小红书网页播放器不支持 `?t=` 跳转）
- 已有视频会自动复用（`--redownload` 强制重下）
- 图文笔记（非视频）暂不支持，会明确报错
- 若提示「页面中没有笔记数据 / 需要登录」：浏览器登录小红书后导出 Cookie（Netscape 格式）存为 `xiaohongshu_cookies.txt`，或在 `.env` 填 `XHS_COOKIE=web_session=...; a1=...`
- 输出在 `runs/xhs_<作品ID>_p1/output/`

## ASR 音频转文本（长视频并行分块 + 内存自适应 + 多引擎）

无官方字幕时，本地 ASR（faster-whisper，CPU int8）把音轨转为带时间戳字幕 JSON/TXT。长视频（默认 **≥30min**）在 `run_local_pipeline.py` 中**自动切分 + 多进程并行**提速，短视频保持单进程原行为。

### 内存自适应（v1.2.0 新增）

自动检测硬件配置，选择最优参数，确保不影响正常使用：

| 硬件（可用内存-余量） | 模型尺寸 | 并行进程 | 分块大小 |
|----------------------|---------|---------|---------|
| ≥12GB 可用 | small（2GB） | 至多4进程 | 20min/块 |
| 4-12GB 可用 | base（0.6GB） | 2进程 | 15min/块 |
| <4GB 可用 | tiny（0.3GB） | 1进程 | 10min/块 |

**余量**：始终保留 4GB 给系统（可通过 `ASR_RESERVE_GB=6` 调大）。

**原理**：`scripts/asr_memory_config.py` 通过 ctypes 检测可用物理内存和 CPU 核数，计算安全配置：
- 模型尺寸：可用内存 - 4GB 余量后，选择能容纳的最大模型
- 并行度：按内存（每 worker 需模型+1GB缓冲）和 CPU 核数取较小值，2核机器强制 1 进程
- 分块大小：内存紧张时缩小（10min），充裕时放大（20min）

**覆盖方式**（优先级：环境变量 > 参数 > 自动检测）：
```bash
# 环境变量覆盖
set ASR_MODEL_SIZE=tiny     # tiny | base | small
set ASR_WORKERS=2            # 并行进程数
set ASR_CHUNK_MINUTES=10     # 每块分钟数
set ASR_RESERVE_GB=6.0       # 保留内存（默认 4GB）

# 参数覆盖
python scripts/run_asr_parallel.py audio.wav out.json --model-size tiny --workers 1
python run_local_pipeline.py --video demo.mp4 --asr-model-size base --asr-workers 2
```

### 模型选择指南

安装时（`setup_windows.bat`）会自动下载两个模型，覆盖不同场景：

| 模型 | 大小 | 适用场景 | 使用策略 |
|------|------|---------|---------|
| **small** | ~2GB | **稳定运行，效率较好** | 内存充裕时默认使用；识别精度最高 |
| **base** | ~0.6GB | **内存紧张时使用** | 可用内存 < 8GB 时自动切换；内存占用仅 small 的 1/3，速度更快 |

**工作方式**：运行 ASR 时，`asr_memory_config.py` 自动检测当前可用内存，减去 4GB 系统余量后，选择能容纳的最大模型。用户无需手动切换——内存够时自动用 small，同时运行其他应用导致内存紧张时自动降级到 base。

**手动切换**（需要时）：
```bash
# 环境变量（临时切换）
set ASR_MODEL_SIZE=base    # 本次会话生效
python run_local_pipeline.py --video demo.mp4

# 命令行参数（单次切换）
python run_local_pipeline.py --video demo.mp4 --asr-model-size base
```

### 长视频自动并行（run_local_pipeline.py）
- 自动：时长 ≥30min 时改用 `scripts/run_asr_parallel.py`（ffmpeg 切 N 块 → `ProcessPoolExecutor` 并行跑 → 按时间偏移合并字幕）。
- 覆盖开关：`--parallel-asr` 强制并行 / `--no-parallel-asr` 强制单进程（与原版一致）；`--asr-workers N`（默认 auto）、`--asr-chunk-minutes M`（默认 auto）、`--asr-model-size SIZE`（默认 auto）。
- 合并结果与单进程**完全一致**，下游抽帧/笔记步骤无感。

### 自动 VAD 检测（默认行为）
`run_asr_parallel.py` 默认自动检测内容密度，选择最快模式：
- 第一块先用带 VAD 的 `asr_subtitle.py`，计算**字幕密度**（字幕条数 ÷ 块时长）
- 密度 > **8条/分钟** → **密集讲课视频** → 后续块用无 VAD 快速模式（快 30%-50%）
- 密度 ≤ **8条/分钟** → 稀疏/访谈/问答 → 后续块保持 VAD
- 强制开关：`--no-vad`（全块无VAD）、`--vad`（全块带VAD）

### 四种 ASR 引擎（scripts/）
| 脚本 | 模式 | 适用 |
|------|------|------|
| `asr_subtitle.py` | VAD 过滤（默认） | 通用，断句/标点干净，适合稀疏/问答 |
| `asr_fast.py` | 关 VAD，小模型快转 | 密集讲课视频更快，内存略高 |
| `asr_ct2.py` | 直连 CTranslate2 | 绕开 MKL 内存分配失败 |
| `run_asr_direct.py` | 单进程无分块 | 调试/短音频，内存自适应 |

> 四者均通过 `ASR_MODEL_SIZE` 环境变量支持模型尺寸切换，设 `OMP_NUM_THREADS`/`MKL_NUM_THREADS=2` 防止 `mkl_malloc: failed to allocate memory`。

### 独立使用（对任意 16k 单声道 wav）
```bash
# 并行分块 ASR（内存自适应，推荐）
python scripts/run_asr_parallel.py runs/xxx/audio_16k.wav runs/xxx/subtitles.json

# 强制小模型+单进程（低内存机器）
python scripts/run_asr_parallel.py audio.wav out.json --model-size tiny --workers 1

# 强制全块无VAD（讲课视频）
python scripts/run_asr_parallel.py audio.wav out.json --no-vad

# 强制全块带VAD（访谈视频）
python scripts/run_asr_parallel.py audio.wav out.json --vad

# 单进程（调试/短音频）
python scripts/run_asr_direct.py audio.wav out.json
```

## Agent 原生模式（无需外部 LLM，省 Key / 账单）

如果 skill 运行在**自带模型的 Agent 工具**里，可以让 Agent 自己的模型来写笔记正文，而**不调用 skill 内置的外部 LLM**（DeepSeek / GLM）。好处：① 不必配 `TEXT_API_KEY`；② Agent 可能更懂你的上下文；③ 全程一个推理上下文，连贯性更好。

> 代价说明：DeepSeek 本身极便宜（20 分钟视频笔记≈8k token，不到 1 分钱）；若宿主 Agent 也是**按 token 计费**（非订阅制），只是把成本从 DeepSeek 账单挪到 Agent 账单，字幕还会在 Agent 上下文滞留整轮。所以本模式最划算的前提是 Agent 模型已是「包月/已付费」。视觉打分（Step 3 / 5）仍走 `VISION_*`，不在本模式范围内。

用法：在流水线命令后加 `--emit-brief`，脚本会跑完「采集素材 + 拼写作 SPEC」，在 `output/_brief.md`（结构化版 `_brief.json`）停下并退出，**不调外部 LLM**。宿主 Agent 读简报写出 `note.md`，再 `md2pdf.py` 渲染。

```bash
# B 站视频：导出简报后停，由 Agent 自带模型写笔记
python run_pipeline.py BV1xx411c7mD --emit-brief
# 本地视频
python run_local_pipeline.py --video /path/to/video.mp4 --emit-brief
```

简报含：基本信息（标题 / 学科 / 目标受众 / 篇幅区间 / 配图目录）、**写作 SPEC**（结构、图文穿插格式、可点击时间戳链接写法、**脑图生成要求**、篇幅参考）、按时间排序的截图清单（文件名 / 时间点 / 跳转链接 / 主题 / 图中文字）、字幕全文；长视频还会按时间段切片给分块素材。启用脑图时，SPEC 里会明确写脑图该画在哪、用什么 Mermaid 语法、图占位格式（Agent 必须照做，否则后续 `extract_mermaid.py` 渲染不到图）。Agent 按 SPEC 把笔记写入 `output/note.md`（图片用 `![图 N 主题](images/文件名.jpg)`，B 站图下方加居中时间戳跳转链接），然后：

```bash
python md2pdf.py --input runs/<BV>_p<N>/output/note.md
```

默认行为（带 `TEXT_API_KEY` 时）完全不变，向后兼容。

### 模型能力不足时怎么办（正文过短）

笔记正文由 `TEXT_MODEL` 生成。部分免费模型（如 `glm-4-flash`）单次只写 1–1.5k 字就自然停止（`finish_reason=stop`，并非被 `max_tokens` 截断），日志会打印：

```
[warn] 正文仅约 1112 字（字幕 5649 字，目标 20866 字），疑似 glm-4-flash 输出能力不足
[warn] 建议：① 询问用户是否切换到更强的 TEXT_MODEL；② 或加 --emit-brief 由宿主 Agent 撰写笔记
```

出现该警告时**不是流水线删了字幕**（字幕全文已完整进入 prompt，日志 `[md] 字幕 N 字` 可核对）。宿主 Agent 应：
1. 默认继续使用用户配置的模型 / Key，不擅自更换；
2. 询问用户是否切换到更强的长文模型（`deepseek-chat`、`qwen-plus` 等）；
3. 若配置的模型余额 / 额度不足，或用户选择让宿主 Agent 写，改用 `--emit-brief`：读 `output/_brief.md` 后直接写 `note.md`，再 `md2pdf.py` 渲染。

低成本缓解：`--segment-minutes N` 把字幕分段分别生成再合并（实测 9.6 分钟视频正文 1112 → 2696 字），代价是章节按时间段拆分、模板小节会重复。

## 脑图模式（思维导图图文模式）

**所有视频都会生成思维脑图**，但是否同时保留截图分两种模式：

| 视频类型 | 默认模式 | 理由 |
|---------|---------|------|
| 长视频（≥30min） | **只做脑图** | 截图会产出上千张文件（100+MB），性价比低；脑图更适合长内容的结构梳理 |
| 短视频（<30min） | **截图 + 脑图并存** | 截图不多且是核心价值，同时用脑图补充结构性内容，两者互补 |

两个维度是**独立开关**，可自由组合：

| 开关 | 作用 | 默认 |
|------|------|------|
| `--brain-map` / `--no-brain-map` | 是否**跳过截图流程**（抽帧/OCR/打分/精选/文字提取） | ≥30min 自动跳过 |
| `--mind-map` / `--no-mind-map` | 是否**生成思维脑图** | 全开 |

常用组合：
- 短视频不画脑图：`--no-mind-map`（纯截图图文）
- 长视频也要截图+脑图：`--no-brain-map`（保留截图，仍会生成脑图）
- 无截图时脑图是**唯一视觉元素**，此时 `--no-mind-map` 会被忽略（否则笔记里没有任何图）

### 触发条件

- **生成脑图**：默认对所有视频启用（长视频为唯一视觉元素，短视频为结构补充）
- **跳过截图**：视频时长 ≥30 分钟，或用户明确要求"只要脑图/不要截图"
- **停止脑图**：用户明确要求"不要思维导图"
- 截图/OCR/视觉打分 API 不可用或不可靠时（只能走脑图）

### 工作流程

```
ASR 字幕 → 写笔记 → 评估内容是否需要脑图 → 生成 Mermaid 图 → 渲染为 SVG → 嵌入 Markdown
```

1. **ASR 语音转文字**：faster-whisper 将音轨转为字幕 JSON
2. **写笔记**：根据字幕写出结构化笔记，**标题作为时间节点索引**
3. **评估内容**：判断每个章节/段落是否适合生成脑图
   - 无截图时：脑图是唯一视觉元素，**必须**生成全局大纲图
   - 有截图时：脑图是**补充**，只给有结构/流程/层级的章节画，控制在 1-4 个
4. **生成 Mermaid 图**：对适合的内容手动编写 `.mmd` 文件
5. **渲染 SVG**：`render_mermaid.py` 通过 mermaid.ink API 渲染，失败时用 `render.html` 浏览器渲染
6. **嵌入 Markdown**：SVG 图片嵌入笔记中；短视频场景下与截图共存，长视频场景下替代截图

### 脑图生成规则

| 内容类型 | 脑图类型 | 说明 |
|---------|---------|------|
| 全局结构 / 多分支大纲 | `mindmap` | 整视频大纲，放全文开头。**禁用 `flowchart` 替代**，mindmap 的树形发散样式更聚合美观 |
| 流程步骤 | `flowchart LR` / `flowchart TD` | Vibe Coding SOP、STAR-L 法则 |
| 时间演进 | `timeline` | AI 编程三阶段 |
| 系统架构 | `flowchart TD`（含 subgraph） | 全站架构设计 |
| 能力层级 | `flowchart LR` | 开发者能力层级 |
| **分类/集合展示** | `flowchart TD` + 子图 `direction LR` | 类型系统、功能模块、技术栈分类，子图内元素并列，子图间纵向演进 |
| 时间线图 | 手写 SVG Gantt | 1小时交付 SOP |

> **重要**：全局大纲/多分支结构必须使用 `mindmap` 语法（树形发散），**不要用 `flowchart TD/LR` 替代**。`flowchart` 的有向箭头和方框样式不适合展现多分支聚合结构，效果不如 mindmap 的树形发散美观。

### 流程图布局最佳实践

**分类/集合图模板**（用于展示技术栈、类型系统、模块分类等并列关系）：

```mermaid
flowchart TD
    subgraph Group1["分类1"]
        direction LR
        A["元素A"] --- B["元素B"]      # --- 无箭头，表示并列关系
        B --- C["元素C"]
    end
    subgraph Group2["分类2"]
        direction LR
        D["元素D"] --- E["元素E"]
    end
    Group1 --> Group2                    # --> 有箭头，表示演进方向
```

**连线规则**：
| 场景 | 连线类型 | 含义 |
|------|---------|------|
| 子图内并列元素（无序集合） | `---` | 无箭头，表示分类/并列关系 |
| 子图内有序元素（步骤链） | `-->` | 有箭头，表示顺序/依赖关系 |
| 子图间主干流程 | `-->` | 有箭头，表示学习/演进方向 |

**关键坑**：`flowchart TD` 父图中，子图内即使写了 `direction LR`，如果**节点之间没有连线**，仍会堆叠成纵向。必须用 `---` 或 `-->` 连接节点，`direction LR` 才能生效。

**不生成脑图的情况**：纯文字概念说明、简单列举、无流程/层级/架构/时间线关系的段落。

### 渲染工具

- `scripts/render_mermaid.py`：通用渲染器，自动扫描 mermaid 目录下所有 `.mmd` 文件，通过 mermaid.ink API 批量渲染为 `.svg`，支持 base64 和 zlib 两种编码策略
  - 用法：`python scripts/render_mermaid.py --mermaid-dir runs/xxx/output/mermaid`
- `templates/mermaid-render.html`：浏览器 fallback — API 失败时将 .mmd 文件拖入浏览器渲染，可批量导出 SVG
- `generate_gantt.py`：根据 JSON 配置文件动态生成甘特图 SVG，**自动根据标签文本长度计算 viewBox 和布局**，无固定数值，标签不会被裁切

### 输出结构

```
runs/<video>_p1/output/
├── *.md              # 脑图图文版笔记（含全局 mindmap + 各章节脑图）
├── *.pdf             # 渲染后的 PDF
├── images/
│   ├── mindmap.svg   # 全局大纲脑图
│   ├── sop.svg       # 流程脑图
│   ├── starl.svg     # STAR-L 法则
│   ├── timeline.svg  # 时间线图
│   ├── architecture.svg  # 架构图
│   ├── levels.svg    # 层级图
│   └── ...           # 其他 SVG
├── mermaid/
│   └── *.mmd         # Mermaid 源文件（渲染器在 scripts/ 和 templates/ 下，统一使用）
└── gantt.svg         # 手动渲染的 Gantt 图
```

## 笔记写作标准

- 以顶级学者身份，融会贯通字幕和截图
- 追求知识完整性，宁可多写不可遗漏
- 保留所有重要细节、公式、定义、例题、做题技巧
- 解释 WHY，不只是 WHAT
- **每张配图带可点击时间戳**，与视频位置对齐
- 截图只补充字幕没讲的考点，不抄非考点内容
- 学科自适应：按标题/简介自动分类（tech / humanities / social_philosophy / general），套用对应模板与字数预算，不要硬编码学科

## ★ 笔记完整性红线（防止“目录式摘要”）

> 笔记的用途是**让人学习**，不是给视频做目录。以下为硬性要求，模型与宿主 Agent 都必须遵守。

1. **完整覆盖**：字幕里出现的每个演示、命令、配置文件、报错与修复过程、方案对比、讲师强调的坑与边界情况，都必须写进正文。禁止用「略」「不再赘述」「详见后文」跳过，禁止把多段技术内容压成一句概括。
2. **篇幅区间（不是硬指标）**：字数由「素材信息量 × 目标受众」推出一个**区间**，不再按时长/帧数/播放量硬算。
   - 口径：`笔记字数 ≈ 内容信息量 × 展开比 × 受众系数`。内容信息量 = 字幕字符数 + 0.35×图中文字字符数（纯演示/代码实录没有口播，只看字幕会低估）；展开比 `1.4 / (1 + 信息量/12000)`（短素材展开多、长素材重复多，比例自然收敛）；受众系数 = 从业者 0.8 / 有常识的爱好者 1.0 / 零基础 1.35。
   - 例：字幕 3,500 字、受众为开发者 → 约 3,100–5,000 字；字幕 9.6 万字的长课 → 约 1.2–2.0 万字；字幕 200 字 + 图中文字 6,000 字的静默演示 → 约 2,200–3,600 字。
   - 区间只是**压缩过度/注水**的判断依据，不是必须写满的任务；先按主题与受众定大纲、定讲法，字数自然落位。
3. **时间线完整**：每个小节标题带真实时间范围，且覆盖素材从开头到结尾；每 5 分钟内容都必须有对应段落。不得只写前半段，也不得凭空编造时间点（常见错误：把别的视频的时间表抄过来）。
4. **返工旧笔记**：若历史笔记明显过短，以 `runs/<...>/subtitles.txt` 完整字幕为唯一内容依据重写，复用 `output/images/` 与 `output/mermaid/` 里已生成的配图；旧笔记可作结构参考，但不得沿用其省略方式或未经字幕支持的说法。
5. **自动告警**：`md_note.py` 在正文低于区间下限或明显高于上限时打印
   `[warn] 正文仅约 X 字（…，参考区间 A–B 字），低于区间下限 …`，
   出现该告警时按「模型能力不足时怎么办」处理，**不得把告警当成正常波动直接交付**。
6. **学科与受众自适应**：`classify_profile()` 会同时判定学科桶（tech / humanities / social_philosophy / general）与受众水平（professional / informed / beginner），据此选择兜底骨架与篇幅区间；`outline_ext.resolve_template()` 优先复用本地经验库（`local/outline_experience.json`）或由模型按视频内容动态拟纲，四桶固定模板只在拟纲不可用时兜底；大纲是可合并/拆分的骨架，不是硬编码小节。分类只需 OpenAI 兼容 HTTP 端点（**不强制依赖 openai SDK**，缺失时自动走 requests），模型不可用时回退本地关键词启发式并打印提示，不会静默变成 general。

## 关键规则

- **抽帧默认 `--mode scene`**（场景切换检测，适合课件/PPT）；纯口播/画面几乎不变或想要均匀间隔帧用 `--mode fixed --interval N`（固定间隔，跳过场景检测）；操作类改用 `--threshold 0.02 --merge-gap 1.5`
- **烧录硬字幕 PPT 视频用 `--slidegap`**：字幕合成在画面里、无独立字幕轨，抽帧落在翻页空挡、避开字幕遮挡；**禁止用 ffmpeg `crop` 裁掉字幕区域（会一起裁掉内容）**，无空挡就接受遮挡
- **话术定点帧自动补**：字幕命中“截图发给/比如这样/像这种/放慢看”等词时，自动在附近补 `cue_*.jpg` 并在精选阶段强制保留；弱提示需后接 0.8s 停顿才触发，避免误报
- **选帧全自动**：`auto_select.py` 按分数 + 主题多样性精选到 `final/`，无需人工 `cp` 挑选帧
- **所有视觉分析走 `score_frames_concurrent.py`**（score / extract 两种模式），不要串行逐帧调用
- **模型分离**：识图用 `VISION_*`，写正文用 `TEXT_*`；长文 / 切块笔记 `TEXT_MODEL` 推荐 `deepseek-chat`（glm-4-flash 长文易截断）
- **输出 Markdown + PDF**，用 Markdown 语法（非 DOCX，不要用 `run.bold`）
- **字幕时间戳格式为 `MMmSSs`**（如 `186m00s`，分钟可超 60），不是 `MM:SS`
- **每个视频/分P 有独立 `runs/<BV>_p<N>/` 目录**，禁止多视频共用
- 帧目录、工作目录保持纯英文路径

## 常见坑与对策（实战沉淀）

### 1. B站 412 风控：下载失败

视频页直下可能被 IP 级 412 拦截，但 `api.bilibili.com` 通常正常。绕过链路（已验证）：

- 用 `bilibili_cookies.txt`（Netscape 格式）逐行解析成 `Cookie:` header
- 调 playurl API 拿 dash 流：视频轨选 720p（id=64），音频轨选 bandwidth 最大
- `curl --http1.1` 下载 m4s 分片，`ffmpeg -i video -i audio -c copy` 合并成 mp4
- 合并出的 mp4 放在 `runs/<BV>_p<N>/` 下，pipeline 会跳过下载直接复用

### 2. 官方 AI 字幕缺失或串台（内容与视频无关）

`player/v2` 返回的字幕 `subtitle_url` 可能为空（需 wbi 签名），且 AI 字幕有串台前科（如行车导航语音）。对策：**先抽查字幕内容与标题主题是否一致**；不一致或缺失则删掉 `*_subtitles.{json,txt}`，用本机语音转文字（ASR，Automatic Speech Recognition，自动语音识别——把视频里说的话转成文字字幕）兜底：

```bash
# 安装 + 取音频轨（16kHz 单声道）
pip install faster-whisper
ffmpeg -y -i <video>.mp4 -vn -ar 16000 -ac 1 /tmp/audio_16k.wav
# 下载模型（国内需镜像 + 禁用 xet）
HF_ENDPOINT=https://hf-mirror.com HF_HUB_DISABLE_XET=1 \
  hf download Systran/faster-whisper-small --local-dir models/faster-whisper-small
# 语音转文字(ASR)：WhisperModel(..., device="cpu", compute_type="int8")，transcribe(language="zh")
python scripts/asr_subtitle.py /tmp/audio_16k.wav runs/<BV>_p<N>/<BV>_p<N>_subtitles.json
```

- faster-whisper small CPU 约 3-5 分钟/8 分钟音频（无 GPU 也能跑）
- 字幕 JSON 格式：`{"body": [{"from": 秒, "to": 秒, "content": "..."}]}`，TXT 每行 `[MMmSSs] 文本`
- **语音转文字(ASR)错词用 deepseek-chat 术语级修正**：`python scripts/fix_subtitles.py <字幕JSON> --video-topic <主题> --extra-terms "poster man→Postman, moke→mock"`（术语表要显式写进 prompt，否则 LLM 保守不改）
- 修正后 `--from-step 6` 重新生成笔记

### 3. PDF 中文豆腐块（本机无 Chrome/Edge / 其他无浏览器环境）

md2pdf 默认调用系统 Edge/Chrome 渲染（Windows 10 自带 Edge，无需额外装）；无浏览器环境才用 weasyprint + TTF 中文字体兜底（`weasyprint`/`pymupdf` 已移入 `scripts/requirements-optional.txt`，非默认依赖）：

- ⚠️ **必须用 TTF 版字体**（TrueType 轮廓）：OTF(CFF) 版会被 fontconfig 拒加载。可用 `https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf`（约 16MB 可变字体，URL 需编码 `%5B` `%5D`）
- 生成：`python scripts/gen_full_note.py <笔记.md> [标题] [字体.ttf]`（内部：md_to_html → 注入 `@font-face` → weasyprint `FontConfiguration` 出 PDF）
- 验证：`pymupdf` 读 PDF，检查 `get_fonts()` 含 Noto Sans SC 且 `get_text()` 中文正常

### 4. 智谱 API 429 限流（并发打分/提取）

免费档并发额度很低，旧默认 16 线程会连锁 429；更糟的是旧实现「部分帧失败 → `exit 2`」，
几张限流失败的帧就会把 Step 3 判死、整条流水线中断。已内置的通用对策：

- `DEFAULT_WORKERS` 默认降到 **4**，可用 `VISION_WORKERS` 覆盖（同时兼容旧配置项 `WORKERS`）；免费档在 `.env` 里建议设 2-4。
- **全局限流闸门**：任一线程遇到 429 / 1113，其它线程在下一次请求前一起退避；`VISION_MAX_RETRIES` 默认 5。
- **部分帧失败不再中断流水线**：结果 JSON 已保存，下游 `auto_select` 只用成功帧；只有全部帧失败才返回非零。
- 手动补打分：`--workers 2 --max-retries 5`；⚠️ `--resume` 按文件名跳过，**失败帧也带 error 会被跳过**，最稳妥是清空输出 JSON 后对整个目录重打分。
- ⚠️ **打分对象是 `selected/` 而非 `scene/`**：scene/ 帧名带时间戳（`frame_0001_00m00s.jpg`），selected/ 是纯编号（`frame_0001.jpg`），scores JSON 的 key 必须与 auto_select 输入的 selected/ 一致

### 5. deepseek 批量修正字幕的行号陷阱

分批让 LLM 修正字幕时，每批 LLM 会重新编号（续编行号），超出批内校验被丢弃、只回写第一批。对策：**不依赖 LLM 回传行号**，改为按输出顺序拼接 + 只提取 `[时间戳] 文本` 行；每轮从原始 JSON 重建输入保证幂等（见 `scripts/fix_subtitles.py`）。

### 6. 新版 PyAV 让本地 ASR 全线崩溃（静态检查发现不了）

症状：装完 `import faster_whisper`、`WhisperModel(...)` 能构造、`--help` 正常，一跑 ASR 就报
`TypeError: open() got an unexpected keyword argument 'metadata_errors'`。
原因：faster-whisper ≤1.2.x 的 `audio.decode_audio()` 仍传 `metadata_errors`，PyAV 15+ 已移除该参数。
对策：**不要靠降级 av**（部分平台 / Python 版本没有旧版预编译 wheel，只能源码编译还可能失败）。
`scripts/audio_compat.py` 会自动选择「旧 av 原生解码」或「ffmpeg 转 16k wav + numpy 读入」，
`asr_subtitle.py` / `asr_fast.py` / `run_asr_direct.py` 均已接入。
`python scripts/doctor.py` 会在安装阶段用 1 秒音频真实转写，并打印当前走的是哪条路径。

### 7. 官方 AI 字幕 CDN 403 / 风控（字幕列表非空但内容拿不到）

症状：`player/wbi/v2` 明明返回了 `ai-zh` 字幕 URL，但 `aisubtitle.hdslb.com` 返回 403 HTML；
旧代码 `json.loads` 直接抛异常让 Step 1 崩，而且因为字幕列表非空，压根不会进入 ASR 兜底。
对策（已内置）：`download_subtitles()` 把「URL 为空 / 下载异常 / body 为空」三种情况统一转
`_asr_fallback()`；同时 Step 1 会**先确保视频已落盘**——旧顺序是先取字幕后下视频，
兜底时工作区还没有音轨，会静默产出空字幕。

### 8. 场景检测 0 帧 → `selected/` 为空 → Step 3 崩

症状：画面平滑变化的视频打印 `[scene] Detected 0 raw scene changes` 后 fallback 到固定间隔帧，
但旧实现把帧写进 `fixed/`，而 `run_pipeline.py` 的 Step 2/3 仍读 `scene/`，
于是 `No .jpg files found`、流水线在打分步骤失败。
对策（已内置）：fallback 帧直接写入 `scene/`，保持目录契约；也可显式 `--mode fixed --interval 20`。

### 9. 广告词表误伤正文 / `.env` 旧配置覆盖代码默认值

症状：科技视频里「资料 / 免费 / 课程」极常见，旧词表单词即命中，再把前后各扩 20 秒，
会把「三者组合 + 结尾结论」整段跳过截图（只影响截图，不删字幕）。
对策（已内置）：默认词表只留明确营销词；`detect_ad_segments()` 改为单行需命中 ≥2 个不同词
（`AD_MIN_HITS=2`，设 1 恢复旧行为）；`AD_CONTEXT_SECONDS` 默认 20 → 10。
⚠️ **已有 `.env` 若从旧 `.env.example` 复制，仍会覆盖代码默认值**，升级后请对照新模板更新
`AD_KEYWORDS` / `AD_CONTEXT_SECONDS` / `FRAME_TRASH_KEYWORDS`。

### 10. 安装源与 CLI 的破坏性变更

- pip 26.x 对清华源可能返回 403（pip 25.x 正常）；`setup_windows.bat` 已默认切阿里云源，安装章节给出双源。
- `huggingface-hub` 2.x 移除了 `huggingface-cli`，命令改为 `hf download`（脚本与文档已同步）。
- WorkBuddy 等 Agent 终端里 `python` 可能指向没装依赖的解释器，而 `run_pipeline.py` 用
  `sys.executable` 拉起所有子脚本；用 `doctor.py` 打印的解释器路径确认，必要时显式 `py -3.12 run_pipeline.py`。

### 11. 最后两步才发现「缺少 openai / markdown」

症状：前五步全部通过，Step 6 写正文报 `RuntimeError: 缺少依赖：pip install openai`；
补完再跑，Step 6b 转 PDF 又报 `RuntimeError: 缺少依赖：pip install markdown`。
原因：`md_note.py` / `note_subject.py` / `md2pdf.py` 都用 `try: import ...` 把依赖做成可选，
而 `requirements.txt` 从未列出 `markdown`；静态 import 检查测不到（都被 try/except 吞了），
只有真正生成正文 / 渲染 PDF 时才炸。
对策（已内置）：

- `call_llm()` 在 `openai` SDK 缺失时自动退回 `requests` 调 `/chat/completions`
  （项目本来就依赖 requests，所有配置的端点都是 OpenAI 兼容的）；装了 SDK 行为不变，
  **openai 保持可选、不新增必需依赖**。
- `markdown` 是 PDF 渲染的必需依赖，已补进 `requirements.txt` 与 `doctor.py` 检查项。

> 这类「可选 import 藏到最后一步才炸」的依赖，正是 `doctor.py` 要把
> `required` 清单和端到端冒烟一起检查的原因。

> **统一对策**：以上第 6/7/8/10/11 类问题都不会被「import 成功 + --help 正常」发现。
> 安装与升级后一律先跑 `python scripts/doctor.py`（`--live` 追加 Key / Cookie 连通性），
> FAIL 修完再跑视频。

## 依赖

```bash
pip install -r scripts/requirements.txt
```

需要 `ffmpeg`（见上方安装）。
