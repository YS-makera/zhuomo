# 当前状态

> 每回合结束前更新。接手时只读这个文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 一句话

代码主体已完成，现在缺的不是功能，是**可核验的证据**（真实工程运行记录、多模型实测、视频）。

**方向定调（勿偏）**：AI 负责语义与决策输入（关键网络、去耦配对、电源轨线宽、替代料排序、自然语言配置），这是本项目的不可替代部分；Python 负责几何计算、最终比较、落盘与回滚，这是防幻觉红线。无 Key 或 `--static-only` 时降级为静态正则，属**对照组**，不是产品的替代形态。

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

方向与口径：`AGENTS.md` §7 的「大模型不参与判定」已废止，改为「AI 负责语义与决策输入，Python 负责计算与落盘」。旧说法与报名立项原文相反，也与 `electrical.py` 的实际调用链相反（模型的 `power_rail_min_width_mm` 直接当判定阈值）。`README.md` 本来就与立项一致，无需改动。

接手方式：读本文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 下一步（按优先级）

1. **修立创商城查询接口**：`wmsc.lcsc.com/ftps/wm/product/search/global` 现返回 404 信封（2026-12-14 实测），导致供应链 3 条规则在真机恒「未确认」、5 类修复里的「补填立创编号」恒 `skipped`。修不好就如实降级并在 README 写明偏差
2. 配 1 家 Key（DeepSeek）跑通 `check`，并把 `check` 与 `check --static-only` 的对照数据写进 README —— 这是「AI 不可替代」唯一硬证据
3. 拿一块真实板子跑一次 `zhuomo check`，结果如实写进 README
4. 立创开源广场 3 块公开工程只读对照，统计误报
5. 三处工程欠账：给 `fix` 加 `--confirm-lcsc`、补第二个 DRC 变差回滚用例（立项要求「两次」）、`check` 补一次 `doctor` 探测
6. 录 5~8 分钟演示视频，终端必须可见

## 已知坑

- `python` 是 Windows 商店占位符，必须 `py -3.12`
- Windows 管道下 CLI 曾因 cp936 编码崩在读线程，已在 `cli.py` 强制 UTF-8
- 供应链规则里的现货/停产是动态数据，查不到时标「未确认」，不许硬判
- 立创商城接口已失效（返回 `{"code":404,"msg":"The static resource is unavailable..."}`）；`tests/` 全用 `catalog_stub` / `search_stub` 假数据，**测试全绿不代表查料能用**，改这块时别只看绿灯
- `cli_bridge.search_library_device()` 是死代码，从未被任何地方调用
- **直连 github.com:443 会间歇性失败**（2026-12-14 17:17 实测 `Failed to connect ... after 21085 ms`，同日 16:00 同一命令却成功）。本机 `127.0.0.1:7897` 有可用代理，push 失败时改用 `git -c http.proxy=http://127.0.0.1:7897 push origin main` 即可；该代理**没有**写进 `.git/config`，以免代理未启动时反而全盘失败

## 禁止触碰

`config/rules.default.yaml` 的规则 ID、`.zhuomo_backups/`、`fix_log.json`、`.env`
