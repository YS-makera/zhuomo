---
name: zhuomo
description: "琢磨 Zhuomo：面向嘉立创 EDA 专业版（lceda-pro CLI + .eprj3）的投板前检查与安全局部自动修复 Skill。适用于 DFM 制造检查、BOM 立创料号/库存/停产核查、替代料推荐、关键信号参考地与去耦检查，以及丝印/过孔/板框/悬空线的可逆修复。"
---

# 琢磨 Zhuomo Agent Skill

本 Skill 规定宿主 Agent 调用 `zhuomo` CLI 完成 EasyEDA Pro（`.eprj3`）投板前检查与局部自动修复的标准工作流。

## 1. 何时调用

当用户提出以下请求时激活本 Skill：
- “投板前帮我检查一下这块板子 / 跑一次 DFM / 查一下有没有漏项”
- “查一下 BOM 里的立创编号有没有缺货、停产或封装不匹配，缺货的给替代料建议”
- “按嘉立创四层板 / 特定板厂工艺要求重审这张板”
- “帮我自动挪一下压焊盘的丝印、修一下贴边过孔或补全板框”

## 2. 强制执行顺序

1. **环境检查（必选）**：
   先执行 `zhuomo doctor --json`，确认 Python 依赖和 `lceda-pro.exe` 可用。若需要实时编辑器 DRC 且 `connected` 为 `false`，提醒用户或确认是否使用内置复检。
2. **如有自然语言工艺要求，先生成临时覆盖配置**：
   调用 `zhuomo nl-config "<用户工艺要求>" --output .tmp_override.yaml`（或在宿主 Agent 侧依据 `config/rules.default.yaml` 白名单字段生成临时 YAML），后续命令均附加 `--config .tmp_override.yaml`。
3. **只读检查（绝不先写盘；零配置宿主 Agent 语义模式优先）**：
   以 Skill 形态运行时，**禁止向用户索要外部 API Key**：请直接按下一节「语义标注接口」先调用 `zhuomo summary <工程路径> --json`，用宿主 Agent 自身推理生成语义 JSON 并通过 `--semantic` 传给 `zhuomo check`。
   - 检查返回 JSON 中的 `semantic_source` 与 `semantic_degraded`；若发生 `semantic_degraded: true`，须向用户说明原因。
   - 需要板图时加 `--html check.html`。先看「差异」中的仅静态记录，逐项解释被省略的风险，不把告警减少等同误报减少。三个语义字段均应给出，未知时标注局限，不编造结论。
   - 按 `ERROR -> WARNING -> INFO` 分组向用户解读问题与坐标。
   - 对缺货/停产/缺编号器件，结合返回 `metadata.candidates` 与电路上下文给出替代料建议与取舍说明（如耐压、精度、基础库优先）。
4. **修复预览（Dry-run diff）**：
   只有当存在 `fixable: true` 的问题且用户希望修复时，先执行不带 `--apply` 的：
   `zhuomo fix <工程路径> --json [--config ...]`
   向用户清晰展示每条拟执行的修改（改前/改后坐标或数值）以及被自动跳过的项（例如因涉及重布线而退让的过孔）。
5. **等待用户明确确认后才落盘**：
   确认 EDA 4.1.93+ 客户端已连接，目标工程已保存并关闭。获得用户明确确认后执行下列命令。未获单独同意不得改用 `--no-drc`。
   `zhuomo fix <工程路径> --apply --json [--config ...]`
6. **核验结果与 `fix_log.json`**：
   - 遇到 `conflict` 时停止操作，告知用户核对备份与并发编辑，不要自动覆盖。
   - 确认 `applied: true`，并检查返回 JSON 中的 `untouched_verified` 是否为 `true`，`rolled_back` 是否为 `false`。
   - 若发生 `rolled_back: true`，完整转述 `rollback_reason` 和备份目录位置，**严禁**跳过校验强行改写原工程。
   - 对所有 `status: "skipped"` 的项，向用户转述精确坐标和编辑器人工处理建议。

## 3. 语义标注接口（零配置模式，宿主 Agent 优先使用）

当作为 Skill 被宿主 Agent（Claude Code / Codex / OpenClaw / Cursor / Antigravity 等）调用时，宿主本身就是已登录的大模型，**不需要用户额外配置 `DEEPSEEK_API_KEY` 等环境变量**。请按以下 5 步执行：

1. **提取精简电路摘要**：
   执行 `zhuomo summary <工程路径> --json`（输出含 `layer_count`、`nets`、`total_components`、`truncated`、`components`；若 `truncated: true` 说明已按 `U* -> C* -> 其他` 截断）。
2. **宿主模型生成语义 JSON**：
   结合 `nets` 与器件连接关系，生成严格 JSON 对象（不要捏造不存在的位号或网络名；低速板确实无关键网络或无芯片去耦电容时，传空数组 `[]` / 空对象 `{}` 即可，规则引擎会尊重你的明确结论）：
   ```json
   {
     "critical_nets": ["USB_DP", "SPI_SCK"],
     "decoupling_pairs": {"C1": "U1"},
     "power_rail_min_width_mm": {"VCC": 0.5, "3V3": 0.3},
     "notes": ["由宿主 Agent 结合电路摘要生成语义标注"]
   }
   ```
3. **写入临时 JSON 文件**（Windows 下优先写临时文件再传路径，避开 PowerShell 引号转义和管道编码问题；Linux/macOS 也支持 `--semantic -` 从 stdin 读取）：
   将上述 JSON 以 UTF-8 写入工作区临时文件 `.tmp_zhuomo_semantic.json`。
4. **带着语义执行只读检查**：
   执行 `zhuomo check <工程路径> --semantic .tmp_zhuomo_semantic.json --json [--config ...]`，确认返回中的 `"semantic_source": "host-agent"` 且 `"semantic_degraded": false`。
5. **立即清理临时文件**：
   检查完成后立即删除 `.tmp_zhuomo_semantic.json`，不污染用户工程或仓库目录。

## 4. 安全红线（禁止越界）

- **禁止**未经用户确认直接运行 `zhuomo fix --apply`。
- **禁止**绕过 `verify_untouched_records` 或 DRC 回滚机制直接手改 `.epcb2` / `.esch2` 文件。
- **禁止**对高密度冲突区域执行自动绕障布线；需要重布线时必须保持 `skipped` 并交给用户回编辑器处理。
- **不承担范围外任务**：本 Skill 不负责自动布线、自动生成原理图及 SPICE 仿真。
