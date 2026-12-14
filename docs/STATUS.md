# 当前状态

> 每回合结束前更新。接手时只读这个文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 一句话

代码主体已完成，现在缺的不是功能，是**可核验的证据**（真实工程运行记录、多模型实测、视频）。

## 进度

- 阶段：证据补全期。截止 2027-02-12，内控线 2027-01-25
- 规模：38 个受控文件、约 4800 行；`rules` / `fixer` / `ai` / `eda` / `reporting` / `cli` 分层
- 实现程度：12 条检查规则、5 类自动修复、5 道安全保险（dry-run / 备份 / 局部退让 / 零差异校验 / DRC 恶化回滚）
- 远程仓库：公开仓 https://github.com/YS-makera/zhuomo （2026-12-14 建成，首批 14 条提交已推送）
- 最新提交：以 `git log -1 --oneline` 为准（本文件随提交更新，哈希会自指）；2026-12-14 建仓推送时为 `02d2d1e`

## 测试基线

```text
py -3.12 run_tests.py
Ran 13 tests ... OK
Cases: 10 / Clean-board False Positives: 0 / Defect Recall: 100.0% / All Exact Match: True
```

改动前后都要复核这组数字，掉一项就算回归。

## 已完成

跨 AI 协作基础设施：`AGENTS.md`（唯一事实源）、`CLAUDE.md` / `GEMINI.md`（指向）、
`docs/STATUS.md`（状态快照）、`docs/项目日志.md`（账本）、`tools/log_entry.py`（条目生成器）。

远程与留痕：GitHub 公开仓 `YS-makera/zhuomo` 已建成并推送 `main`（14 条提交），`origin` 已建立 upstream 跟踪。

接手方式：读本文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 下一步（按优先级）

1. 修 README 与报名立项的口径冲突：立项写「模型不参与判定」，README 写「AI 负责语义理解与替代料决策」
2. 拿一块真实板子跑一次 `zhuomo check`，结果如实写进 README
3. 立创开源广场 3 块公开工程只读对照，统计误报
4. 多模型实测（申报 6 家，先跑通 DeepSeek 拿到第 1 家证据）并留日志
5. 录 5~8 分钟演示视频，终端必须可见

## 已知坑

- `python` 是 Windows 商店占位符，必须 `py -3.12`
- Windows 管道下 CLI 曾因 cp936 编码崩在读线程，已在 `cli.py` 强制 UTF-8
- 供应链规则里的现货/停产是动态数据，查不到时标「未确认」，不许硬判

## 禁止触碰

`config/rules.default.yaml` 的规则 ID、`.zhuomo_backups/`、`fix_log.json`、`.env`
