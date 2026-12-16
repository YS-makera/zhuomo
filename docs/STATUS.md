# 当前状态

> 每回合结束前更新。接手时只读这个文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 一句话

代码主体已完成，现在缺的不是功能，是**可核验的证据**（真实工程运行记录、多模型实测、视频）。

**方向定调（勿偏）**：AI 负责语义与决策输入（关键网络、去耦配对、电源轨线宽、替代料排序、自然语言配置），这是本项目的不可替代部分；Python 负责几何计算、最终比较、落盘与回滚，这是防幻觉红线。无 Key 或 `--static-only` 时降级为静态正则，属**对照组**，不是产品的替代形态。

## 进度

- 阶段：证据补全期。截止 2027-02-12，内控线 2027-01-25
- 规模：45 个受控文件、约 4470 行；`rules` / `fixer` / `ai` / `eda` / `reporting` / `cli` 分层
- 实现程度：12 条检查规则、5 类自动修复、5 道安全保险（dry-run / 备份 / 局部退让 / 零差异校验 / DRC 恶化回滚）
- 远程仓库：公开仓 https://github.com/YS-makera/zhuomo （2026-12-14 建成，首批 14 条提交已推送）
- 最新提交：以 `git log -1 --oneline` 为准（本文件随提交更新，哈希会自指）；2026-12-14 建仓推送时为 `02d2d1e`

## 测试基线

```text
py -3.12 run_tests.py
Ran 22 tests ... OK
Cases: 10 / Clean-board False Positives: 0 / Defect Recall: 100.0% / All Exact Match: True
```

改动前后都要复核这组数字，掉一项就算回归。

## 已完成

跨 AI 协作基础设施：`AGENTS.md`（唯一事实源）、`CLAUDE.md` / `GEMINI.md`（指向）、
`docs/STATUS.md`（状态快照）、`docs/项目日志.md`（账本）、`tools/log_entry.py`（条目生成器）。

远程与留痕：GitHub 公开仓 `YS-makera/zhuomo` 已建成并推送 `main`（14 条提交），`origin` 已建立 upstream 跟踪。

方向与口径：`AGENTS.md` §7 的「大模型不参与判定」已废止，改为「AI 负责语义与决策输入，Python 负责计算与落盘」。旧说法与报名立项原文相反，也与 `electrical.py` 的实际调用链相反（模型的 `power_rail_min_width_mm` 直接当判定阈值）。`README.md` 本来就与立项一致，无需改动。

三处立项欠账已还清：`fix --confirm-lcsc`（人工确认编号补填，端到端实测写回 `C25744`）、`check` 执行前 `lceda-pro` 环境预检（超时压到 4s、`--no-doctor` 可跳过、只写 stderr 不改退出码）、第二个 DRC 变差回滚用例（五项缺陷全量修复时整库回滚）。

根目录补 `LICENSE`（MIT，与 `pyproject.toml` 声明一致），GitHub 侧 License 不再为空。

可交付性兜底：`check` / `fix` 在「路径不存在」「找不到 `pcb/*.epcb2`」「解析到 0 个图元」三种情况下直接报错退出（退出码非 0），不再像以前那样对空目录输出「未发现问题」；`README.md` 新增「当前状态 Pre-alpha + 已知限制」与「3 分钟验证（不装 EDA、不配 Key）」两节，陌生人按文档三步就能看到真实报告。

解析器补真实覆铜：真实 EDA 的覆铜边框 `path` 是「源数组的数组」（`[[15,15,"L",...]]`），原来只处理扁平数组，导致真板覆铜一律读不到；`_parse_poly_path` 已支持嵌套并加回归测试。实测 555 例程板读回 `pours: 2`（GND 顶层/底层）。

Agent 接入路径打通：新增 `zhuomo skill install [--target <dir>]` 与 `zhuomo skill show`，一条命令把内置 `SKILL.md` 装进宿主 Agent 的 skills 目录（默认 `~/.claude/skills/zhuomo`）；本机已实测装到 `.claude/skills/zhuomo` 与 `.agents/skills/zhuomo` 并被宿主识别。`README.md` 新增「用 Agent 直接使用（推荐方式）」章节，含安装命令、自然语言示例与 Skill 的硬性行为约束。

对外声明：`README.md` 顶部已加 Pre-alpha 警示（已经能用的 4 项 / 还不能用的 3 项），GitHub 仓库简介前缀加「【开发中 Pre-alpha】」，避免有人按现状安装后误判成成品。

**阶段 2 真机联调（2026-12-15）**：用 EDA 4.1.78 真实创建并带内容（真实库器件 `RES-TH_BD3.0-L9.0-P13.0-D0.6`、4 条走线、过孔、焊盘、丝印文本）的 `.eprj3` 探针工程跑通全链路。修掉真实 `.epcb2` 的 5 类字段差异：`PAD` 用 `centerX/centerY + defaultPad{width,height,padType} + num`、`VIA` 用 `centerX/centerY + viaDiameter`、文本记录类型是 `STRING` 不是 `TEXT`、`LAYER_PHYS` 层号在记录 id 数组里、多 PCB 工程要跳过空模板 `PCB1`。`check` 在该真实板上识别 5 条告警（1 缺编号 + 4 悬空走线）；`fix --apply` 删掉 4 条悬空走线，`fix_log.json` 记录 DRC 前后均 `passed=true, violationCount=0`、未涉及区域零差异通过。

**DRC 联调踩到的坑（已修）**：`lceda-pro open --path <工程.eprj3>` 新开的 session 只显示 Start Page，直接调 `pcb_Drc.check` 报「指定的主题消息在对应的画布内没有相关订阅」。修法：`cli.py` 先 `_find_open_session()` 复用已有 alive 会话，再 `_activate_pcb()` 用 `.epcb2` 的 `DOCHEAD.uuid` 调 `openDocument` 打开选中的 PCB，然后才跑 DRC；本流程创建的会话结束才关闭，复用的会话不关。

**立创商城实时查料仍然失败**：`LcscLookupClient(enable_network=True).find_candidates("C25744")` / `"STM32F103C8T6"` 均返回 `[]`（HTTP 200 但报 404 信封），2 条规则恒「未确认」、「补填编号」恒 `skipped`（需 `--confirm-lcsc` 人工确认）。

接手方式：读本文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 下一步（按优先级）

1. **修立创商城查询接口**：`wmsc.lcsc.com/ftps/wm/product/search/global` 现返回 404 信封（2026-12-14 实测），导致供应链 3 条规则在真机恒「未确认」、5 类修复里的「补填立创编号」恒 `skipped`。修不好就如实降级并在 README 写明偏差
2. 配 1 家 Key（DeepSeek）跑通 `check`，并把 `check` 与 `check --static-only` 的对照数据写进 README —— 这是「AI 不可替代」唯一硬证据
3. 立创开源广场 3 块公开工程只读对照，统计误报（真实 `.eprj3` 解析与真机 DRC 已用自建探针工程联调通过）
4. 录 5~8 分钟演示视频，终端必须可见

## 已知坑

- `python` 是 Windows 商店占位符，必须 `py -3.12`
- Windows 管道下 CLI 曾因 cp936 编码崩在读线程，已在 `cli.py` 强制 UTF-8
- 供应链规则里的现货/停产是动态数据，查不到时标「未确认」，不许硬判
- 立创商城接口已失效（返回 `{"code":404,"msg":"The static resource is unavailable..."}`）；`tests/` 全用 `catalog_stub` / `search_stub` 假数据，**测试全绿不代表查料能用**，改这块时别只看绿灯
- `cli_bridge.search_library_device()` 是死代码，从未被任何地方调用
- **`check` 默认联网查料，每次白等约 10 秒**：接口返回 404 后仍要等 `LcscLookupClient` 超时（实测 10.0s vs `--offline-supply` 0.29s）。修接口前，演示与批量对照一律加 `--offline-supply`
- 直连 `github.com:443` 可能间歇性失败（2026-12-14 实测：同一命令 16:00 成功、17:17 失败）。push 失败时改走本机代理重试即可；代理端口属本机环境，不写死进 `.git/config`，也不在此留档
- **真机 DRC 必须先把选中的 PCB 打开**：`lceda-pro open --path` 的 session 默认停在 Start Page，直接调 `pcb_Drc` 会报「画布内没有相关订阅」；同一工程已在别的 session 打开时，新 session 项目 API 全为 null（要复用已有 alive 会话）。`cli.py` 的 `_find_open_session + _activate_pcb` 已处理
- **真实 `.epcb2` 字段名与合成数据不同**：`centerX/centerY`、`defaultPad`、`num`、`viaDiameter`、文本记录类型是 `STRING`、`LAYER_PHYS` 层号在 id 数组里、多 PCB 时先选体积最大的（跳过空模板 `PCB1`）。写新解析代码时要同时覆盖两种形态
- **新建 session 里 PCB 图页会卡在 `notLoaded`**：`openDocument` 返回 `undefined` 也不报错。必须先等 `getReadyState()=='ready'` 且 `getAllPcbsInfo()` 非空再开；还不行就 `lceda-pro stop` + 杀掉全部 `lceda-pro` 进程后重开（残留渲染进程会抢画布）
- **删/建连线后立刻导网表会读到全空**：要先 `save()` → 关文档 → 重开 → 再导（`sch_ManufactureData.getNetlistFile`）
- **EDA 会在工程目录生成库缓存文件**（32 位十六进制文件名，约 400 KB）：属运行产物，已在 `.gitignore` 忽略，别误提交

## 禁止触碰

`config/rules.default.yaml` 的规则 ID、`.zhuomo_backups/`、`fix_log.json`、`.env`
