---
name: zhuomo
description: "琢磨 Zhuomo：面向嘉立创 EDA 专业版（lceda-pro CLI + .eprj3）的投板前检查与安全局部自动修复 Skill。适用于 DFM 制造检查、BOM 立创料号/库存/停产核查、替代料推荐、关键信号参考地与去耦检查，以及丝印/过孔/板框/悬空线的可逆修复。"
---

# 琢磨 Zhuomo Agent Skill

本 Skill 规定宿主 Agent 调用 `zhuomo` CLI 完成 EasyEDA Pro（`.eprj3`）投板前检查与局部自动修复的标准工作流。

Windows 单文件版安装后，优先检查 `$env:LOCALAPPDATA\Zhuomo\bin\zhuomo.exe`。文件存在时，在 PowerShell 将下文命令开头的 `zhuomo` 换成 `& "$env:LOCALAPPDATA\Zhuomo\bin\zhuomo.exe"`。其他安装方式仍按原命令调用。只读离线检查无需连接 EDA 或另外申请模型 Key。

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
   以 Skill 形态运行时，**禁止向用户索要外部 API Key**：请直接按下一节「语义标注接口」先调用 `zhuomo summary <工程路径> --all-pins --json`，用宿主 Agent 自身推理生成语义 JSON 并通过 `--semantic` 传给 `zhuomo check`。
   - 检查返回 JSON 中的 `semantic_source` 与 `semantic_degraded`；若发生 `semantic_degraded: true`，须向用户说明原因。
   - 需要板图时加 `--html check.html`。先看「差异」中的仅静态记录，逐项解释被省略的风险，不把告警减少等同误报减少。三个语义字段均应给出，未知时标注局限，不编造结论。
   - 按 `ERROR -> WARNING -> INFO` 分组向用户解读问题与坐标。
   - 对缺货/停产/缺编号器件，结合返回 `metadata.candidates` 与电路上下文给出替代料建议与取舍说明（如耐压、精度、基础库优先）。
4. **修复预览（Dry-run diff）**：
   只有当存在 `fixable: true` 的问题且用户希望修复时，先执行不带 `--apply` 的：
   `zhuomo fix <工程路径> --json --html preview.html [--config ...]`。使用独立、未占用的新报告路径。
   向用户清晰展示每条拟执行的修改（改前/改后坐标或数值）以及被自动跳过的项（例如因涉及重布线而退让的过孔）。
5. **等待用户明确确认后才落盘**：
   确认 EDA 4.1.93+ 客户端已连接，目标工程已保存并关闭。获得用户明确确认后执行下列命令。未获单独同意不得改用 `--no-drc`。
   `zhuomo fix <工程路径> --apply --json --html applied.html [--config ...]`。另选新文件名，保留预览。
6. **核验结果与 `fix_log.json`**：
   - 遇到 `conflict` 时停止操作，告知用户核对备份与并发编辑，不要自动覆盖。
   - 确认 `applied: true`，并检查返回 JSON 中的 `untouched_verified` 是否为 `true`，`rolled_back` 是否为 `false`。
   - 若发生 `rolled_back: true`，完整转述 `rollback_reason` 和备份目录位置，**严禁**跳过校验强行改写原工程。
   - 对所有 `status: "skipped"` 的项，向用户转述精确坐标和编辑器人工处理建议。

## 3. 语义标注接口（零配置模式，宿主 Agent 优先使用）

宿主 Agent 可直接推理，无需额外 API Key。下列流程适用阶段 2.5。先检查 `doctor --json` 的 `skills` 字段，若本机副本为 `outdated`，提示用户同步并在新会话加载。

1. 执行 `zhuomo summary <工程路径> --all-pins --json`。`pins` 给出所有已解析焊盘、脚号、名称和网络，`no_connect` 为原理图明确的 NC 记录，null 代表未取得可靠标记。空网不能单独证明缺陷。大板可从 `--max-components 100 --offset 0` 开始，按 `next_offset` 续读至 null。合并后核对 `total_components`，跨页查找供电器件与电容。未读完不可断言没有风险。
   - 单次整板输出含 `topology_review`。结合器件用途核对 CC 终端和 I²C 上拉。电阻支路仅为候选，确认另一端网络和电压域。未知的外部上拉、控制器配置和 NC 意图列为待核。分页时跨页合并后再分析。
2. 根据实际网络、功能与引脚生成严格 JSON，三个业务字段都要给出。下例仅演示 555 板的一个配对，不可照搬。

   ```json
   {
     "critical_nets": [],
     "decoupling_pairs": [
       {"capacitor":"C5","target":"U1","power_net":"VBAT","target_pin":"8","reason":"C5 跨接 VBAT 与 GND，8 脚是 VDD，4 脚是 RESET"}
     ],
     "power_rail_min_width_mm": {"VBAT": 0.5},
     "notes": ["线宽为演示阈值，须按负载复核"]
   }
   ```

   兼容旧映射 `{"C5":"U1"}`。优先给出脚号与理由，排除定时、耦合、使能、复位和晶振负载。C 编号电容与 U/IC 编号芯片须有共用非地供电网。电池端滤波、缺脚名、用途不明要列出不确定性。关键网络排除电源与地。只有核实没有候选时才明确给空数组或空映射。无法完成判断时说明局限并保留静态对照。
3. 用 `--semantic -` 从标准输入传 UTF-8 JSON，或用系统临时目录新建唯一名称的 UTF-8 文件。不要覆盖现有文件。
4. 执行 `zhuomo check <工程路径> --semantic <文件路径或-> --json`。默认同时用 `--html check.html` 生成可点击的离线报告，选择未占用的报告路径并给用户本地链接。若用户只要终端结果则省略。离线查板用 `--offline-supply` 并说明未核库存。核对 `semantic_source`、`semantic_degraded`、`semantic_context.pair_evidence` 和顶层 `review_items`。解释未采纳的输入、估算和仅静态或仅语义的差异。即使 `findings` 为空，也须转述待复核项。
   - 引导用户从「优先复核」点选告警，在去耦候选中切换供电和地线路径，或在线宽组中查看全部告警线段与端点示例。前三项只用于导航，仍要核对全部记录和待复核项。地线路径不代表高频回流，端点示例不代表电流方向。
   - 按 `width_groups` 逐网陈述线宽问题，保留 `element_ids` 和阈值来源，按需展开 `findings`。相对缺口排序只供复核，不能直接推断载流失效。
   - 需要核实绕线时，用真实端点运行 `zhuomo path <工程路径> <起点位号.脚号> <终点位号.脚号> --layer 1 --json`。供电与地线分别测量，报告直线距离、指定层路径长度和线段 ID。`ok=false` 时保留原因，不得用整网总长替代，不凭此判断路。地线路径不能代表高频回流。
5. 若用户要复核电源线宽，初检使用 `--offline-supply --html report.html`，将宿主语义作为可复用的 `labels.json` 交付。用户从“线宽复核”导出决定后，执行 `zhuomo check <工程路径> --semantic labels.json --review review.json --html reviewed.html --json`，保持原配置和规则范围，使用新的输出文件名。根据 `width_review.networks` 对照原建议、人工决定与复检值，待复核保留原阈值。不得将预览或告警减少描述为 PCB 修复。
6. 完成后仅清理本次创建的临时语义文件，保留用户提供的输入、复检需要的语义文件和要求生成的报告。

## 4. 安全红线（禁止越界）

- **禁止**未经用户确认直接运行 `zhuomo fix --apply`。
- **禁止**绕过 `verify_untouched_records` 或 DRC 回滚机制直接手改 `.epcb2` / `.esch2` 文件。
- **禁止**对高密度冲突区域执行自动绕障布线；需要重布线时必须保持 `skipped` 并交给用户回编辑器处理。
- **不承担范围外任务**：本 Skill 不负责自动布线、自动生成原理图及 SPICE 仿真。
