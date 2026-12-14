# 琢磨 Zhuomo

> #嘉立创EDA AI生态热身赛

面向 **嘉立创 EDA 专业版（`lceda-pro CLI` + `.eprj3` 工程格式）** 的投板前检查与安全局部自动修复命令行工具及 Agent Skill。

项目采用 **“AI 负责电路语义理解与替代料决策 + 纯 Python 负责精确几何校验与安全落盘”** 分工：既通过模型解决传统静态脚本在陌生板子上误报高、缺料不会选替代品的问题，又保证全部坐标计算、备份校验和回滚确定可控、不受模型幻觉影响。

## 核心能力

### 1. 12 条投板前检查规则（3 大类）

| 类别 | 规则 ID | 检查内容 | 可自动修复 |
| --- | --- | --- | --- |
| 制造 | `MFG_SILKSCREEN_OVERLAP` | 丝印压焊盘或过孔 | 是 |
| 制造 | `MFG_VIA_TO_EDGE` | 过孔距板边过近（默认 `< 0.30mm`） | 是 |
| 制造 | `MFG_PAD_SPACING` | 焊盘间距不足（默认 `< 0.30mm`） | 否 |
| 制造 | `MFG_BOARD_OUTLINE_OPEN` | 板框未闭合存在开口 | 是 |
| 供应链 | `SUP_MISSING_LCSC` | 器件缺失立创编号 | 是 |
| 供应链 | `SUP_OUT_OF_STOCK` | 立创编号无现货 | 否（AI 推荐替代料） |
| 供应链 | `SUP_EOL_PART` | 器件停产 | 否（AI 推荐替代料） |
| 供应链 | `SUP_FOOTPRINT_MISMATCH` | 封装与器件实际尺寸不匹配 | 否 |
| 电气 | `ELEC_POWER_TRACE_WIDTH` | 电源线过细（结合下游负载评估） | 否 |
| 电气 | `ELEC_DANGLING_NET` | 悬空走线 / 未连接残线 | 是 |
| 电气 | `ELEC_CRITICAL_REF_GND` | 关键信号缺少完整参考地 | 否 |
| 电气 | `ELEC_DECOUPLING_DISTANCE` | 去耦电容离芯片电源脚过远 | 否 |

### 2. 五道安全落盘保险

1. **默认只读不改**：`zhuomo fix` 默认只生成修改预览（diff），显式传入 `--apply` 才写盘；
2. **写前带时间戳备份**：自动复制完整 `.eprj3` 目录至 `.zhuomo_backups/`；
3. **局部退让原则**：若挪动过孔或对象需要绕障重布线，自动跳过该项并给出人工定位指引，绝不强行绕线；
4. **未涉及区域零差异校验**：写入后比对 `.epcb2` / `.esch2` 有效记录，确认非目标图元 100% 一致；
5. **DRC 变差自动回滚**：复跑 DRC 报错增加即自动还原原备份并记录原因，最终写入 `fix_log.json`。

## 环境要求与安装（Windows）

- Windows 10 / 11 + 嘉立创 EDA 专业版客户端（`lceda-pro.exe` V4.1.60+）
- Python 3.10+（推荐 Python 3.12）

```powershell
# 本地可编辑安装
py -3.12 -m pip install -e .

# 或通过 pipx 安装
pipx install .
```

配置模型密钥（见 `.env.example`）：

```powershell
$env:DEEPSEEK_API_KEY="your-key"
```

## 快速使用

```powershell
# 1. 检测本地 lceda-pro CLI、Python 依赖与模型 Key 状态
zhuomo doctor

# 2. 只读检查（开启 AI 语义标注）
zhuomo check path\to\MyBoard

# 3. 仅跑纯静态规则对照
zhuomo check path\to\MyBoard --static-only

# 4. 用自然语言生成临时工艺覆盖配置
zhuomo nl-config "四层板工艺，过孔离板边按 0.4mm 检查" --output override.yaml

# 5. 修复预览（dry-run diff，不改文件）
zhuomo fix path\to\MyBoard

# 6. 人工确认过的立创编号直接补填（可重复传，缺料查不到时用）
zhuomo fix path\to\MyBoard --apply --confirm-lcsc R5=C25744 --confirm-lcsc C1=C1525

# 7. 确认后执行安全落盘与备份校验
zhuomo fix path\to\MyBoard --apply

# 8. 查料接口异常时跳过联网，只跑离线规则（避免每次白等约 10 秒）
zhuomo check path\to\MyBoard --offline-supply
```

## Agent Skill

Agent Skill 规范文件位于 [skill/SKILL.md](skill/SKILL.md)，规定了宿主 Agent 在调用本工具时必须遵循的 `doctor -> check -> diff 预览 -> 人工确认 -> apply -> 核对 fix_log.json` 流程。

## 运行测试

```powershell
py -3.12 run_tests.py
```

### 可运行测试案例与预期结果（均包含在 `run_tests.py` 中）

| 案例名称 | 输入与验证内容 | 预期结果 |
| --- | --- | --- |
| 干净板基线测试（`clean_2layer` / `clean_4layer_12parts`） | 无缺陷的 2 层与 4 层合成 `.eprj3` 工程 | 12 条规则全部通过，`0` 误报 |
| 阈值边界值测试（`0.29 / 0.30 / 0.31mm`） | 对 `MFG_VIA_TO_EDGE` 与 `MFG_PAD_SPACING` 分别注入 `0.29`、`0.30`、`0.31mm` 间距 | `0.29mm` 精确命中报错，`0.30mm` 与 `0.31mm` 均通过 |
| 5 项自动修复与零差异校验（`test_apply_fixes_all_five_rules_with_zero_untouched_diff`） | 同时注入丝印冲突、过孔贴边、板框开口、缺立创编号、悬空走线并执行 `--apply` | 自动备份原工程，5 项全部修复且复检告警归零，非目标图元零差异校验通过，生成 `fix_log.json` |
| 阻塞跳过与 DRC 恶化回滚（`test_blocked_via_is_skipped_without_rerouting` / `test_drc_regression_triggers_verbatim_rollback`） | 过孔内移路径被无关走线阻挡；以及人为制造复跑 DRC 报错增加 | 阻塞过孔标记 `skipped` 并给出人工指引（不强行重布线）；DRC 恶化时整库回滚，`.epcb2` 与修改前逐字节一致 |

## 目标验收表

| 立项目标项 | 当前状态 | 验收命令 / 证据 |
| --- | --- | --- |
| 12 条投板前检查规则（制造 4 + 供应链 4 + 电气 4） | 已完成初版（合成集 100% 检出），待真实工程微调 | `py -3.12 run_tests.py`（[rules/](src/zhuomo/rules)） |
| 3 项 AI 能力（电路语义标注 / 替代料推荐 / 自然语言转 YAML） | 已完成核心代码与回退机制，待多厂商实测 | `zhuomo check` / `zhuomo nl-config`（[ai/](src/zhuomo/ai)） |
| 5 项局部自动修复 + 五道安全保险（dry-run/备份/退让/零差异/回滚） | 已完成代码并在合成工程闭环通过，待真机重载验证 | `zhuomo fix [--apply]`（[fixer/](src/zhuomo/fixer)） |
| 接入 `lceda-pro CLI`、`doctor` 探测与 `Agent Skill` 交付 | 已跑通本地 `lceda-pro doctor`，待连接运行中编辑器实测 `PCB_Drc` | `py -3.12 -m zhuomo doctor`（[skill/SKILL.md](skill/SKILL.md)） |
| 可重建 Golden 测试集（边界值、多规模/板型、混合缺陷与回滚） | 已完成并全绿通过（16 单元测试 + 10 Golden 用例） | `py -3.12 run_tests.py`（[tests/golden/generator.py](tests/golden/generator.py)） |
| 立创开源广场 3 块公开工程只读对照（静态 vs AI 语义） | 待下载公开工程实测 | `zhuomo check <proj> [--static-only]` |
| 多模型厂商同一任务兼容性实测与验证留档 | 待配置 API Key 后实测 | `zhuomo providers --verify <proj>` |

## 多模型厂商实测记录（待实测填充）

> 规则：同一作品版本 + 同一测试样例实测通过方可计数；同一厂商仅计 1 次。

| 厂商 | Provider ID | 模型名称及版本 | 同一测试样例 | 运行命令 | 状态与记录文件 |
| --- | --- | --- | --- | --- | --- |
| DeepSeek | `deepseek` | `deepseek-chat`（待实测标注精确版本） | 待定 | `py -3.12 -m zhuomo providers --verify <proj>` | 待实测 |
| Google | `google` | `gemini-2.5-flash`（待实测标注精确版本） | 待定 | `py -3.12 -m zhuomo providers --verify <proj>` | 待实测 |
| 阿里云通义千问 | `qwen` | `qwen-plus`（待实测标注精确版本） | 待定 | `py -3.12 -m zhuomo providers --verify <proj>` | 待实测 |
| 智谱 AI | `zhipu` | `glm-4-plus`（待实测标注精确版本） | 待定 | `py -3.12 -m zhuomo providers --verify <proj>` | 待实测 |
| 月之暗面 | `moonshot` | `moonshot-v1-8k`（待实测标注精确版本） | 待定 | `py -3.12 -m zhuomo providers --verify <proj>` | 待实测 |
| MiniMax | `minimax` | `MiniMax-Text-01`（待实测标注精确版本） | 待定 | `py -3.12 -m zhuomo providers --verify <proj>` | 待实测 |

## 开源广场真实工程实测对照（待实测填充）

| 工程名称 | 纯静态规则告警 / 误报 | 开启 AI 语义标注告警 / 误报 | 备注 |
| --- | --- | --- | --- |
| 公开工程 1 | 待测 | 待测 | 只读检查，不改动原文件 |
| 公开工程 2 | 待测 | 待测 | 只读检查，不改动原文件 |
| 公开工程 3 | 待测 | 待测 | 只读检查，不改动原文件 |
