## v1.7.0 · 动态大纲 + 本机模型配置页

本次新增 3 项能力、修复 1 组小红书解析问题，命令行参数全部向后兼容。

### ✨ 新增

- **动态大纲与经验库**：不再死套四桶固定模板。`scripts/outline_ext.py` 先复用本地相似主题经验（`local/outline_experience.json`，端点本地数据不入库），否则让模型按视频内容拟纲并沉淀经验；两者都不可用时才回退固定模板。prompt 与简报明确「大纲骨架可合并/拆分」。
- **`--requirement` 用户补充要求**：作为最高优先级透传进 prompt、长视频切块与 `_brief.md`/`_brief.json`，与通用要求冲突时以该条为准。
- **本机模型配置页（Generate UI）**：`python ui/model_config.py` 打开本机页面，点选智谱同平台模型预设、二次确认后只改 `.env` 的 `TEXT_MODEL` 一行；自动备份、原子替换、不回显 Key、只监听 `127.0.0.1` + 随机 token。不用再手改 `.env`。自检：`python ui/selftest.py`。

### 🐛 修复

- 小红书短链展开带 cookie，并从 `/login?redirectPath=` 解出含 `xsec_token` 的真实地址；`__INITIAL_STATE__` 兼容 `undefined` / `new Set(...)` / `NaN`，修掉「页面中没有笔记数据」静默失败。

### 📦 分发与边界

- `update_skill.py` 白名单补齐 4 个新文件，端点自动更新可完整拿到新功能。
- `.gitignore` 补 `!ui/model-config.html` 例外；cookie 备份、`docs/dev-standards/`、`docs/git-use/`、`local/` 保持本地不入库。

### ✅ 验证

`ui/selftest.py`、`outline_ext.py --selftest`、全量 `py_compile` 全通过；拟入库文件敏感信息扫描无真实密钥或登录态。

完整变更与遗留见 [`docs/changelogs/2026-12-31-v1.7.0.md`](https://github.com/rowanlin-dev/video-notes-pipeline/blob/main/docs/changelogs/2026-12-31-v1.7.0.md)；设计文档见 [`docs/designs/feature-designs/2026-12-31-feat-动态大纲与模型配置页/`](https://github.com/rowanlin-dev/video-notes-pipeline/tree/main/docs/designs/feature-designs/2026-12-31-feat-动态大纲与模型配置页)。

> 升级方式：在已安装目录运行 `python update_skill.py`（自动更新器会备份旧文件并保留 `.env` / `local/` 等本地数据）。
