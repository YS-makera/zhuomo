# 琢磨 Zhuomo

[![CI](https://github.com/YS-makera/zhuomo/actions/workflows/ci.yml/badge.svg)](https://github.com/YS-makera/zhuomo/actions/workflows/ci.yml)
![Tests](https://img.shields.io/badge/tests-246%20passed%20%7C%2012%20Golden%20100%25-brightgreen)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

> #嘉立创EDA AI生态热身赛 ｜ AI Agent 赛道参赛作品

面向 **嘉立创 EDA 专业版（`lceda-pro CLI` + `.eprj3` 工程格式）** 的投板前检查与安全局部自动修复命令行工具及 Agent Skill。

**核心分工**：AI 负责电路语义与决策输入（关键网络、去耦配对、电源轨线宽、替代料排序、自然语言工艺配置），纯 Python 负责毫米级几何计算、修改预览、写后重读与原生明细级 DRC 恶化逐字节回滚。模型判断仍需工程师复核。

### 先看这块板最需要复核的三件事

安装当前源码版 CLI 和 Skill 后，在 Agent 里说「用琢磨检查这个工程，给我板图和修复预览」。默认只读，不需要额外模型密钥。也可以直接运行

```powershell
zhuomo check ".\项目\示例.eprj3" --quick --preview --json
```

首检只运行一次。`--quick` 自动生成 HTML 和 JSON，不要同时加 `--html` 或 `--output`。进度写入标准错误流，标准输出保留 JSON。建议从工程外的可写工作区执行。默认写到当前目录的 `reports/zhuomo/check-…`，位置在工程内或不可写时，Windows 会尝试 `%LOCALAPPDATA%\Zhuomo\reports`。报告含工程信息，请勿提交到共享仓库。

指定位置时加 `--report-dir "<工程外可写父目录>"`。程序会新建独立子目录，权限被拒时直接提示，不会改写到别处。只有目录重名才会换名，最多尝试 5 次。

在 PowerShell 中直接运行上面的命令，避免重定向输出。让 Agent 打开检查报告时，它会先用返回 JSON 的顶层 `html` 打开 `report.html`，可按网络或问题类型筛选定位。修复预览是第二个入口，路径取自 `preview` 对象的 `html` 字段。`preview.planned` 是已生成的方案数，`skipped` 是跳过数，`blocked` 说明无法预览的原因。`summary` 指向全引脚摘要，`details` 保留逐条证据。首检使用本地静态规则，不联网查料，不运行原生 DRC。需要 AI 判断时再说「深入分析电路」，宿主读取摘要并通过 `--quick --semantic labels.json --expect-source <首检的source.sha256>` 绑定同一版本重新检查。

支持 `.eprj3` 工程、`.epcb2` 和只读的单板 `.epro2` ZIP（唯一明文 `.epru`，最大 64 MiB）。其他封装需在嘉立创 EDA 打开用户指定原件并另存为 `.eprj3`。多板请选择具体 PCB。导线组缺失时需在原工程核实连接。仅在缺组线段坐标完整、板框可核验且预览明确放行时允许丝印移位。指纹只证明两次读取的输入内容一致，不能证明历史副本等同于原件。旧版 Windows 包未包含新入口。

**Windows 首次试用**　已有试用包时，解压后双击 `Zhuomo.exe`，选「打开样板报告」，在浏览器点选 C1 → U1.1 对比 10 mm 直线与 18 mm 走线。也可选择自己的工程进行离线静态检查。使用已有 AI 助手时再选择安装宿主 Skill，新开会话并提供工程位置。无需另外申请模型 Key。详见 [Windows 试用说明](docs/Windows试用说明.txt)。

**快速入口**：[评审核验入口](docs/评审快速核验入口.md) · [安装后 3 分钟离线演示](#3-分钟验证它能跑不装-eda不配-key) · [三块开源真板对照](#开源广场真实工程实测对照) · [多模型实测记录](#多模型厂商实测记录) · [目标验收表](#目标验收表)

> **当前版本状态（Public Beta · 公开测试中）**
> - **已验证可用**：14 条投板前只读检查、5 类局部自动修复 + 五道安全保险、`doctor` 环境自检、离线交互 HTML 定位报告（`check --html`）、零配置宿主 Agent Skill（`summary` + `--semantic`）、免 Key 嘉立创 SMT / LCSC 实时查料（含并发预取与熔断降级）、自定义 OpenAI 兼容端点（`--base-url` / `--model`）。
> - **实测证据**：自动化 `246 tests OK` + Golden `12/15/0/0`；[三块开源广场真板对照](#开源广场真实工程实测对照)已完成三轮几何修复复测与人工工程复核（687 段供电线宽召回 **`37.7% → 96.2%`**，内电层面积与 EDA 导出 Gerber 交叉校验 `871.3 vs 867.7 mm²`）；555 临时副本已用 EDA `4.1.128` 原生 `pcb_Drc.checkDetailed` 实测覆盖全部 5 类自动修复与回滚。
> - **进行中与使用边界**：[阶段四多模型实测](#多模型厂商实测记录)已锁定 `555-v1` 固定任务；**官方已测 6/6 家、通过 6/6 家**（Batch 3：DeepSeek `deepseek-flash`、月之暗面 `kimi-k3.1-pro`、通义千问 `qwen3.8-max`、智谱 `glm-5.4`、MiniMax `MiniMax-M4`、Google `gemini-3.5-flash` 均 5/5；通义千问另有 `qwen4-max` 4/5 与 Batch 2 `qwen-plus` 4/5、`qwen-max` 1/5 未通过；Google `gemini-pro-latest` 429；Batch 1 4/5 留档），同厂商只计一次。自动写盘建议先在工程副本验证，完整边界见 [当前状态与边界](#当前状态与边界)。

## 先看一块板

运行下方「3 分钟验证」或 `zhuomo check <工程> --semantic labels.json --offline-supply --html compare.html` 后，用浏览器本地打开即可离线查看板图定位、搜索位号、筛选静态与语义「差异」并查看未采纳项复核原因：

| 555 呼吸灯板 · 静态 vs 宿主语义差异定位 | 错误语义输入自动拦截与降级复核 |
| :---: | :---: |
| ![555 交互定位报告](docs/assets/html-diff-555.png) | ![错误语义复核报告](docs/assets/html-review-555.png) |
| 语义检出仅静态漏报的 `C1 → U2.4 VCC`（红点高亮），并区分同网 `CE` 与 `RESET` | 自动拒绝定时脚 `C3 → U1` 与电阻目标 `C1 → R4`，同时在复核区保留静态差异 `C2` |

报告在同一份快照上重跑静态电气规则，按规则、图元、位置及去耦目标网络与脚号匹配差异（未比较同一告警的措辞变化）。文件自带脚本与板图，含工程名、布局及模型备注，分享前请审阅内容。

### 判断一条配对是否可信

执行 `zhuomo summary <工程> --json`，先读器件的 `pins`。默认列出全部器件。大板可加 `--max-components 100 --offset 0`，按 `next_offset` 续读到 null，再汇总标注。直接调用模型会一次发送完整摘要，可能超出上下文。可用分页宿主流程处理大板。

以下是一个配对的格式示例。线宽按实际负载核定。

```json
{
  "critical_nets": [],
  "decoupling_pairs": [
    {"capacitor":"C5","target":"U1","power_net":"VBAT","target_pin":"8","reason":"100 nF 跨接 VBAT 与 GND，8 脚是 VDD"}
  ],
  "power_rail_min_width_mm": {"VBAT":0.5}
}
```

兼容旧映射 `{"C5":"U1"}`。用 `check --semantic` 回放时，检查 `semantic_context.pair_evidence` 中的网络、脚名、理由和不确定性。自动采纳范围是 C 编号电容与 U/IC 编号芯片。缺脚名时只对可识别电源网按同网焊盘估算。距离为焊盘中心直线距离，实际回路须另查。部分输入被拒时保留合法配对，整项失效时回退静态规则。完整输入中的明确空集合仍有效。

对同一电容，脚号、补零编号和能唯一定位的脚名可以合并。多条有效标注指向不同供电脚时，整组转人工复核。兼容 `VCC/VDD`、`VDD1`、`VCC_1`、`VDD_A` 等写法。多单元符号按部件关联引脚属性，可从原理图中用一致的器件和符号 UUID 补齐。换脚、脚名冲突或符号缺失时保留未知，不按位号猜测。

查看 `review_items` 复核被拒输入、估算和两种检查的差异。它们单独计数，不能仅凭告警减少判定质量提高。`zhuomo doctor --json` 中 `skills` 可检查本机两份 Skill 与仓库版本是否一致。

### 555 呼吸灯复核 · 2026-12-18

| 实验 | 结果 | 能证明什么 |
| --- | --- | --- |
| 原板离线静态检查 | 2 条去耦提示，0 条丝印冲突 | 按真实 LEFT_BOTTOM 锚点计算包围盒，旧算法把锚点当中心产生 18 条疑似冲突 |
| 固定语义回放 | 3 条提示。C1 → U2.4 VCC 10.54 mm，C2 → U2.5 BAT 26.45 mm，C5 → U1.8 VDD 12.32 mm | C1 仅语义命中。C2 可能为电池端滤波。C5 已排除同网 RESET。未进行独立模型盲测 |
| 混合错误标注 | 拒绝 C3 → U1 和 C1 → R4，保留 C5 → U1 | C3 接 TRIG、THRES，R4 不符合目标芯片角色。C2 作为仅静态提示保留在复核区 |
| 临时副本单点注入 | C1 丝印坐标从 (15,22) 移到 (15,23) mm，冲突 1 → 0 | 4.1.128 原生 DRC 前后 0 违规，非目标有效记录一致，原板哈希未变 |
| 板框缺口与回滚 | 555 副本缩短末边 20 mil，补齐 0.508 mm。编辑器按新增图元 ID 读回第 11 层的两个端点 | 修复前后原生 DRC 均为 0。另一次实验在原生复检通过后人为抛出异常，回滚后与注入缺口时逐字节相同 |

样例原板在严格格式校验下已有 5 项缺字段；`format validate --lenient true` 前后均为 0 错误、5 警告、1 提示。文字几何按包围盒估算，未验证实际制板效果。

## 核心能力

### 1. 14 条投板前检查规则（3 大类）

**没有 PCB 也可以试用**　运行 `zhuomo start --demo`，打开返回的本地报告。练习板是合成样例，料号仅作演示。点击「阻容两端同网」能看到 R1 的两个焊盘分别标出 1、2 和 GND。再点「查看修复对比」，本次仅预览移动丝印。接线问题需要结合电路用途确认，程序不会擅自改网。

**数值来源**　离线首检的 `summary.json` 中，`value_source` 标明 PCB 实例（`pcb`）、原理图实例（`schematic`）或器件库默认值（`device`）。按此顺序读取，显式清空、同级冲突或未解析的表达式均保留为空。默认值只说明工程里的标注，采购和装配需另核 BOM。两端同网规则仅检查标准 R/C 数字位号、两个不同脚号且网络名完全相同的有效焊盘，跳线、预留位及特殊布局须人工判断。

**查看丝印遮挡**　运行 `zhuomo check "<工程>" --quick --preview --json` 后打开返回的 `html`，点击「丝印间距与遮挡」，或在报告地址末尾加 `#silk`。位号和独立文字按原锚点、角度及字高绘制。黄框是估算的文字边界，红色标出与焊盘或过孔的交集，橙色标出进入最小间距的区域。未模拟精确字体、阻焊开窗及所有封装图形。

**丝印如何找空位**　先按八个方向试移。若没有合适位置，且能确认单一闭合板框，则沿文字自身方向展开二维网格搜索。默认半径 2 mm，网格步长 0.05 mm。搜索保留文字朝向，按实际写入精度核对间距与位移，找不到合适位置就跳过。修复对比显示规划时文字包络到同面焊盘、贯通焊盘或过孔的最小估算净距。请同时核对移位后标注与引脚的对应关系。

**只修你选的项目**　打开 `preview.html`，勾选后点「导出所选 JSON」，交给 Agent 复核。也可以直接告诉 Agent「只预览 C13，先别写入」。用户确认当前方案后，Agent 才能让琢磨写入并复检。跳过的项目留给人工处理。

```powershell
zhuomo fix "<工程>" --selection "<导出的.json>" --offline-supply --json
zhuomo undo "<工程>" --json
```

上面两条命令都只预览。确认修改时在第一条后加 `--apply`。确认撤销时在第二条后加 `--apply --expect-source <撤销预览返回的source_sha256>`。操作前请保存并关闭目标工程。撤销只恢复本次写入的 PCB，工程或备份已变化时会停止。修复日志默认在工程根目录，也可用 `--fix-log` 指向本次备份目录里的 `fix_log.json`。

**快速查看与选项复核**　打开 `report.html` 后用左右方向键切换当前分组的记录。丝印记录可点「查看此项移位」直接跳转。修复页支持按位号、图元 ID 或规则搜索。「选中可见项」仅选中筛选结果，清除搜索仍保留勾选。导出包含全部已选项，点「只看已选」可逐一核对。分享检查报告时请保留同目录的 `preview.html`，其中可能包含工程信息。

**写入时看进度**　确认要修改的项目后，保留复核时的参数，追加 `--apply --html "<尚不存在的文件.html>" --open-progress`。同一工程的多项修改建议放在一次确认和写入中。终端每 5 秒报告当前阶段和耗时，进度走 stderr，`--json` 的结果走 stdout。浏览器显示本地进度并自动切换为结果。关闭页面不会取消任务，切勿重复提交。远程终端可以省略 `--open-progress`。仅预览时不需要上述写入参数。

**哪些情况会停止**　`preview.blocked` 表示只能查看证据和可用的移位示意。`preview.scope=silkscreen` 表示原理图连接仍待核，限制为所选丝印平移，写入必须经过原生 DRC。选择文件与工程指纹和重新计算的操作不符时，需重新预览。`.epro2` 始终只读。

**电气复核**　仅在两脚电容具有明确正极脚名或能识别成对正负丝印时检查极性。未识别到标记不代表极性正确。正负端、料号和实际电压由人确认。大小写不同的网络分开检查，只有写法唯一时才允许忽略大小写匹配。

| 类别 | 规则 ID | 检查内容 | 可自动修复 |
| --- | --- | --- | --- |
| 制造 | `MFG_SILKSCREEN_OVERLAP` | 丝印与焊盘或过孔间距不足 | 是 |
| 制造 | `MFG_VIA_TO_EDGE` | 过孔距板边过近（默认 `< 0.30mm`） | 是 |
| 制造 | `MFG_PAD_SPACING` | 焊盘间距不足（默认 `< 0.30mm`） | 否 |
| 制造 | `MFG_BOARD_OUTLINE_OPEN` | 板框未闭合存在开口 | 是 |
| 供应链 | `SUP_MISSING_LCSC` | 器件缺失立创编号 | 是 |
| 供应链 | `SUP_OUT_OF_STOCK` | 立创编号无现货 | 否（AI 推荐替代料） |
| 供应链 | `SUP_EOL_PART` | 器件停产 | 否（AI 推荐替代料） |
| 供应链 | `SUP_FOOTPRINT_MISMATCH` | 封装与器件实际尺寸不匹配 | 否 |
| 电气 | `ELEC_PASSIVE_SAME_NET` | 两端同网的两脚电阻、电容，显示脚号和目标网络 | 否 |
| 电气 | `ELEC_CAP_POLARITY` | 正极接地、另一端接疑似正电源，提示人工复核 | 否 |
| 电气 | `ELEC_POWER_TRACE_WIDTH` | 电源线过细（结合下游负载评估） | 否 |
| 电气 | `ELEC_DANGLING_NET` | 悬空走线 / 未连接残线 | 仅限无已知铜接触的孤立候选 |
| 电气 | `ELEC_CRITICAL_REF_GND` | 关键信号缺少完整参考地 | 否 |
| 电气 | `ELEC_DECOUPLING_DISTANCE` | 去耦电容离芯片电源脚过远 | 否 |

当 PCB 实例和匹配的原理图都未指定料号时，`summary --json` 将内嵌器件库中的料号放入 `lcsc_candidates`，标注 `lcsc_source=device_candidate`。`lcsc` 保持为空，`check` 在待复核项中列出候选，不据此查询库存或自动补填。显式清空和冲突也需人工核对。没有可用候选且确实缺号时才报告 `SUP_MISSING_LCSC`。

#### 从告警追到具体走线

已有宿主 Agent 时，按 Skill 流程即可。以下命令用于复核同一块板的证据。示例位号取自第二块练习板，请按实际焊盘替换。

```powershell
zhuomo summary .\Board.eprj3 --all-pins --json
zhuomo path .\Board.eprj3 C3.1 U2.8 --layer 1 --json
zhuomo path .\Board.eprj3 C3.2 U2.4 --layer 1 --json
zhuomo check .\Board.eprj3 --static-only --offline-supply --no-doctor --json
```

- `summary --all-pins --json` 在已解析的器件焊盘中保留空网。`no_connect` 给出原理图页、器件、符号、脚和属性 ID，null 表示未获得可靠证据。默认摘要仍只列有网脚。整板一次输出时另附 `topology_review`，列出 CC1/CC2、SDA/SCL 候选网络和双端 R 器件的另一端。需核实端口用途、内部配置、外部上拉和电压域。
- `path` 只计算指定层上端点完全相连的 LINE 最短中心线路径，默认顶层。两个焊盘中心各自必须在 0.001 mm 内唯一匹配走线端点。缺证据返回退出码 1 和 `ok=false`。不处理跨层、底层器件镜像、圆弧、铜皮、段内相交或高频回流。
- `check` 的 `width_groups` 在同网、同阈值、同来源内分组，最窄线宽与阈值之比小的排前。各组保留图元 ID，`findings` 仍逐段列出。最后一条命令仅用于离线静态对照。

#### 一眼看清路径与局部修复

```powershell
zhuomo check .\Board.eprj3 --static-only --offline-supply --no-doctor --html check.html
zhuomo fix .\Board.eprj3 --offline-supply --html preview.html
```

第一条为离线静态示例。已有宿主语义时可换成 `--semantic labels.json`。打开 `check.html`，首页「优先复核」按错误、电气警告（线宽按相对缺口）、去耦候选距离、其余警告与提示的顺序取前三项。仅静态对照项保留在全部记录内。排序用于安排复核顺序，不改变规则和严重度。

- 点击去耦候选，可在供电与地线路径之间切换。虚线为焊盘中心距，橙色高亮为已确认的顶层直线段，可展开逐段 ID、层号、长度和宽度。地脚需有明确功能名，无法唯一匹配时会提示待核。
- 点击线宽组查看低于阈值的线段。恰有两个 J / CN 位号时，可切换到端点示例。各取按名称排序的首个同网脚，只为展示一条路径，未推断电流方向。线宽复核仍可单独导出。
- 第二条仅生成预览。`fix --html` 要求使用未占用的新文件名。只有在确认后执行写入时才可另加 `--apply --html applied.html`，复核写入结果、目标告警、非目标记录和 DRC 状态。位置图以操作前的板图为底，橙圈标原位置，青点标目标位置。图形仅供定位。跳过、冲突和回滚按引擎实际结果展示。

### 2. 五道安全落盘保险

1. **默认只读不改**：`zhuomo fix` 默认只生成修改预览（diff），显式传入 `--apply` 才写盘；
2. **写前带时间戳备份**：自动复制完整 `.eprj3` 目录至 `.zhuomo_backups/`；
3. **局部退让原则**：若挪动过孔或对象需要绕障重布线，自动跳过该项并给出人工定位指引，绝不强行绕线；
4. **写后复检** 对照所选 PCB 的非目标有效记录，重读目标坐标或料号，复跑选中规则。
5. **回滚** 原生 DRC 未完成、新增违规、间距恶化或写后重读不符时，恢复本次修改的 PCB。若检测到外部并发改写则保留现场并要求人工核对。

复检先匹配规则、错误类型、图层、关联对象及类型，以及报告提供的网络。对象更换或同组违规增加会触发回滚。坐标、显示序号、说明文字和图层排列顺序单独变化时允许保留修复。过孔移动后还会从 PCB 重读过孔与跟随走线的网络。

再按同组间距不足量（`clearance - minDistance`）从大到小逐项比较。只提供实际间距时检查是否缩小，只提供间距要求时检查是否提高。两次都没有间距字段时只比较身份和数量。剩余记录的字段不再可比时回滚。原生接口的两项数值均以 10 mil 为单位。

在 555 临时副本上，3、1、4 mil 三种间距均产生 13 条原生违规。对同一对过孔，3 → 1 mil 被拦截，3 → 4 mil 可保留改善。4 mil 仍低于要求的 5.9843 mil，须继续处理。

非目标记录按文档段、图元类型、ID 联合校验。目标 PCB 文档段不在文件末尾时拒绝追加。板框优先读工程声明的 `OUTLINE` 层，无图层表的旧工程沿用层号 11。图层冲突、锁定或复杂板框会跳过补线。部分板框路径解析失败时，保留可读段供检查，相关告警标为待核，并暂停补线、过孔内移和丝印移动。直线缺口用 `POLY` 连接，实测编辑器未显示旧版写入的独立 `LINE`，仅凭 DRC 通过无法证明板框闭合。

## 环境要求与安装（Windows）

**单文件版**内置 Python、依赖和检查规则，供 Windows x64 试用。不写系统 PATH。两个安装按钮均只写当前用户目录，遇到不同版本的程序或 Skill 会停下并保留原件。CLI 可用 `.\Zhuomo.exe start --demo` 或 `.\Zhuomo.exe start --project "工程路径"`，输出 JSON 报告路径。双击启动时自动打开浏览器。仅宿主模式使用 AI 语义，工程修复仍须独立预览与确认。

**从源码构建试用包**　在安装项目依赖的 Windows x64 Python 3.12 环境中执行以下命令。输出位于 `dist/windows/`，试用包名为 `Zhuomo-Windows-x64.zip`。构建产物不随 Git 分发。

```powershell
py -3.12 -m pip install -e . "pyinstaller==6.22.3"
py -3.12 tools/build_windows.py
py -3.12 tools/smoke_windows.py
```

**源码或 pip 安装**

- Windows 10 / 11。以下开发安装方式需要 Git 和 Python，首次安装需下载依赖。
- 如需联动 EDA，请安装嘉立创 EDA 专业版客户端（CLI 要求 `lceda-pro.exe` V4.1.60+，原生 `checkDetailed` DRC 复检要求 **4.1.93+**；我们已在 **4.1.78 / 4.1.128** 真机实测）
- Python 3.10+（推荐 Python 3.12）

**方式一：从 GitHub 直接安装（不需要 clone）**

```powershell
py -3.12 -m pip install "git+https://github.com/YS-makera/zhuomo.git"
```

需要本机已装 git。装完 `zhuomo --version` 能出版本号即成功。

**方式二：clone 后本地开发安装**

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

## 当前状态与边界

已经实测可用的：14 条只读检查、5 类局部自动修复 + 五道安全保险、`doctor` 环境自检、离线交互 HTML 定位报告、零配置 Agent Skill。当前处于公开测试期（阶段 5 试用准备中，六家厂商 Batch 3 实测已完成），对正式量产板执行 `--apply` 前建议先在工程副本试用。

**已知限制**

- **立创商城实时查料已接入免 Key 接口**：`LcscLookupClient` 通过嘉立创 SMT 器件搜索 + 立创详情接口兜底，内置并发预取与失败断路器（连续 3 次网络异常自动降级，避免断网时久等）；离线或批量对照仍可用 `--offline-supply` 跳过联网（详见快速使用第 8 条）
- **三种语义标注来源**（`semantic_source` 与降级状态 `semantic_degraded` 会在报告头和 JSON 中明确标出）：
  - `host-agent`（零配置 Skill 模式推荐）：由宿主 Agent 先运行 `zhuomo summary <proj> --json`，推理后再通过 `zhuomo check <proj> --semantic <file | ->` 注入语义，不需额外配置 API Key；注意 `--semantic` 与 `--static-only`、`--provider`、`--base-url`、`--model`、`--timeout` 互斥（混用会报错退出），若环境变量里已有 Key 则自动优先采纳 `--semantic`；
  - `ai`：独立运行时通过 `DEEPSEEK_API_KEY` 等 6 家厂商或 `--base-url` / `--model` 自定义 OpenAI 兼容端点（如本地 Ollama）调用模型；
  - `static`：未配置密钥或显式传 `--static-only` 时自动降级为静态正则/阈值，报告头明确给出 `语义降级提示`（不代表工具报错）。
- **写入前** 保存并关闭目标工程，保留 EDA 客户端连接。程序两次独立打开工程，等待项目树、目标 UUID 与画布就绪，再逐条比较违规。未连接时默认拒绝写入。显式 `--no-drc` 仅做内置复检，不能证明原生 DRC 通过。请先在副本试用，勿并发编辑。
- **传入空目录或非 `.eprj3` 工程会直接报错退出**（退出码非 0），不会再输出“未发现问题”
- 仅 Windows 验证过；`python` 是商店占位符的机器请一律用 `py -3.12`

## 3 分钟验证它能跑（不装 EDA、不配 Key）

在空目录打开 PowerShell，首次下载耗时取决于网络。三分钟从安装完毕后造板开始。请在同一窗口执行以下命令。

```powershell
git clone https://github.com/YS-makera/zhuomo.git
Set-Location zhuomo
py -3.12 -m venv .venv
$zhuomoPy = ".\.venv\Scripts\python.exe"
& $zhuomoPy -m pip install -e .

# 造一块带 3 个缺陷的合成板（生成器在 tests/ 里，因此这一步需要 clone 后的仓库）
& $zhuomoPy -c "from pathlib import Path; from tests.golden.generator import GoldenSpec, create_synthetic_eprj3; print(create_synthetic_eprj3(Path('demo_board'), GoldenSpec(name='demo', defects=[{'type':'silkscreen_overlap'},{'type':'via_to_edge','clearance_mm':0.2},{'type':'dangling_net'}])))"

# 只读检查：预期命中 3 条
& $zhuomoPy -m zhuomo check demo_board --static-only --offline-supply --no-doctor --html check.html

# 修复预览：预期给 3 条 planned 操作和前后坐标，不写盘
& $zhuomoPy -m zhuomo fix demo_board --offline-supply --no-drc
```

真实输出（2026-12-14 在本机实测）：

```text
- 模式: `static` | 规则数: 12 | 命中: 3 (可自动修复: 3)
| ERROR   | `MFG_VIA_TO_EDGE`        | 是 | (35.00, 0.50) | 过孔 via_edge_1 距板边仅 0.200mm（要求 >= 0.30mm） |
| WARNING | `MFG_SILKSCREEN_OVERLAP` | 是 | (10.00, 10.00) | 丝印 'R1' 压在焊盘或过孔上（间距 < 0.10mm） |
| WARNING | `ELEC_DANGLING_NET`      | 是 | (42.00, 10.00) | 存在悬空走线 trk_dangling_1（网络: FLOAT_SIG） |

| `planned` | `MFG_VIA_TO_EDGE` | `move_via_inward` | `via_edge_1` | (35.0, 0.5) -> (35.0, 0.65) |
```

三步都跑出上面这些，说明工具在你机器上是通的；后续换成你自己的 `.eprj3` 工程目录即可。

## 快速使用

```powershell
# 1. 检测本地 lceda-pro CLI、Python 依赖与模型 Key 状态
zhuomo doctor

# 2. 只读检查（开启 AI 语义标注 / 自定义端点）
zhuomo check path\to\MyBoard
zhuomo check path\to\MyBoard --base-url http://127.0.0.1:11434/v1 --model qwen2.5:7b

# 2b. 零配置宿主 Agent 语义接入（Skill 模式默认路径，免配外部 API Key）
zhuomo summary path\to\MyBoard --json
zhuomo check path\to\MyBoard --semantic .tmp_zhuomo_semantic.json --json

# 2c. 已配置相应密钥且允许发送电路摘要时，指定模型和读超时（会使用 API 额度）
zhuomo check path\to\MyBoard --provider moonshot --model kimi-k3.1-pro --timeout 240 --json --html check.html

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

# 8. 离线环境或批量对照时跳过在线查料
zhuomo check path\to\MyBoard --offline-supply
```

## 在离线板图中复核电源线宽

```powershell
zhuomo check MyBoard --semantic labels.json --offline-supply --html report.html
# 在浏览器打开 report.html，在“线宽复核”逐网选择并将导出的 review.json 放到当前目录
zhuomo check MyBoard --semantic labels.json --review review.json --html reviewed.html
```

每个电源网络可采纳原建议、使用当前静态配置值、自定义阈值（0.1–10 mm）或保持待复核。待复核沿用原检查值。面板列出全部相关走线，点一段即可定位。整板语义备注可能包含未经核实的估计，请结合负载、铜厚、长度与温升判断。预览只改变线宽告警计数，正式结果由 Python 重读工程计算。告警减少不代表板图已修复。

复核文件 `zhuomo.width-review.v1` 只保存输入摘要和逐网决定。请保留原语义 JSON、配置和 `--rules` 范围。初检也可显式使用 `--static-only`，复检时沿用该参数，此时不能采纳 AI 建议。直接在线调用模型的报告只供预览。`--review` 固定离线，不调用模型、不查库存、不写 PCB，输出须用新文件名。若初检联网查料，复检的供货告警可能变化。见[无 Key 合成板示例](docs/评审快速核验入口.md)。

## 用 Agent 直接使用（推荐方式）

本项目按 **Agent Skill** 交付：宿主 Agent（Claude Code、DSH、Cursor 等支持 `SKILL.md` 的客户端）加载
[skill/SKILL.md](skill/SKILL.md) 后，你只要用自然语言提要求，Agent 会自己按
`doctor → check → diff 预览 → 等你确认 → apply → 核对 fix_log.json` 的顺序调用 `zhuomo` CLI，
不会跳过确认直接改你的板子。

**一条命令装好 Skill**（先按上面装好 `zhuomo` CLI）：

```powershell
# 默认装到 ~/.claude/skills/zhuomo
zhuomo skill install

# 装到其它宿主 Agent 的 skills 目录
zhuomo skill install --target "$HOME\.agents\skills\zhuomo"

# 只看当前内置的 SKILL.md，不安装
zhuomo skill show
```

装完重启（或新开）宿主 Agent 会话即可被识别。之后直接用自然语言，例如：

```text
帮我检查一下 D:\boards\MyBoard 这块板能不能投板，缺料给替代建议。
按四层板工艺、过孔离板边 0.4mm 重审一遍，能安全修的先给我出 diff。
```

Skill 里写死的行为约束（详见 [skill/SKILL.md](skill/SKILL.md)）：

- **先只读后写盘**：`check` 永远先跑，`fix` 默认只给 diff；没有你的明确确认不执行 `--apply`
- **写前备份、写后校验**：自动备份到 `.zhuomo_backups/`，比对未涉及区域零差异
- **DRC 变差自动回滚**：复检新增违规或同组间距恶化时恢复目标 PCB，并把原因写进 `fix_log.json`
- **需要重布线就退让**：不强行绕障，标 `skipped` 并给出精确坐标让你回编辑器处理
- **不做范围外的事**：不自动布线、不生成原理图、不做 SPICE 仿真

不用 Agent 也可以，下面的 CLI 命令是同一套能力。

## 运行测试

```powershell
py -3.12 run_tests.py
```

### 可运行测试案例与预期结果（均包含在 `run_tests.py` 中）

| 案例名称 | 输入与验证内容 | 预期结果 |
| --- | --- | --- |
| 干净板基线测试（`clean_2layer` / `clean_4layer_12parts`） | 无缺陷的 2 层与 4 层合成 `.eprj3` 工程 | 14 条规则全部通过，`0` 误报 |
| 阈值边界值测试（`0.29 / 0.30 / 0.31mm`） | 对 `MFG_VIA_TO_EDGE` 与 `MFG_PAD_SPACING` 分别注入 `0.29`、`0.30`、`0.31mm` 间距 | `0.29mm` 精确命中报错，`0.30mm` 与 `0.31mm` 均通过 |
| 5 项自动修复与零差异校验（`test_apply_fixes_all_five_rules_with_zero_untouched_diff`） | 同时注入丝印冲突、过孔贴边、板框开口、缺立创编号、悬空走线并执行 `--apply` | 自动备份原工程，5 项全部修复且复检告警归零，非目标图元零差异校验通过，生成 `fix_log.json` |
| 过孔连接保护（[回归用例](tests/test_via_contact.py)） | 圆弧或同网走线中段接触过孔，或直线端点跟随移动 | 只有唯一端点距过孔中心不超过 0.001 mm 的直线才可跟随。预演检查支线、焊盘、过孔和实心铺铜的同网断连（含过孔自身与同网/未知网络过孔、焊盘的原有接触），以及异网或未知网络接触。通孔检查各铜层，随动线只看所在层，填充保留挖空。可疑填充或可能碰到仅有边界的异网铺铜时跳过。写后重读发现风险则回滚 |
| 阻塞跳过与 DRC 恶化回滚（`test_blocked_via_is_skipped_without_rerouting` / `test_drc_regression_triggers_verbatim_rollback`） | 过孔内移路径被无关走线阻挡；以及人为制造复跑 DRC 报错增加 | 阻塞过孔标记 `skipped` 并给出人工指引（不强行重布线）；DRC 恶化时恢复目标 PCB，`.epcb2` 与修改前逐字节一致 |

## 目标验收表

| 立项目标项 | 当前状态 | 验收命令 / 证据 |
| --- | --- | --- |
| 14 条投板前检查规则（制造 4 + 供应链 4 + 电气 6） | 已完成初版（合成集 100% 检出）；真实 EDA 4.1.78 工程的 `.epcb2` 字段差异已修（`centerX/centerY`、`defaultPad`、`num`、`viaDiameter`、`STRING`、`LAYER_PHYS` 数组 id、多 PCB 选择），待更大真实板验证 | `py -3.12 run_tests.py`（[rules/](src/zhuomo/rules)） |
| 3 项 AI 能力（电路语义标注 / 替代料推荐 / 自然语言转 YAML） | 555-v1 电路语义标注已通过 6/6 家官方实测。替代料推荐和自然语言转 YAML 已实现，待补独立演示证据 | `zhuomo check` / `zhuomo nl-config`（[ai/](src/zhuomo/ai)） |
| 5 项局部自动修复 + 五道安全保险（dry-run/备份/退让/零差异/回滚） | 合成板与 555 临时副本（EDA 4.1.128 原生 DRC）均已覆盖全部 5 类：丝印（1→0，DRC 0→0）、板框（0.508 mm POLY 补齐，DRC 0→0）、过孔（S2 同网过孔/焊盘断连拦截 + 安全对照 1→0，DRC 0→0）、孤立走线（1→0，DRC 0→0 + 异常回滚）、料号补填（未确认退让 + `R1=C23186` 1→0，无新增 DRC） | `zhuomo fix [--apply]`（[fixer/](src/zhuomo/fixer)） |
| 接入 `lceda-pro CLI`、`doctor` 探测与 `Agent Skill` 交付 | 已跑通 `lceda-pro doctor`；真实工程实测 `PCB_Drc` 联动通过（`passed=true`，0 违规） | `py -3.12 -m zhuomo doctor`（[skill/SKILL.md](skill/SKILL.md)） |
| 可重建 Golden 测试集（边界值、多规模/板型、混合缺陷与回滚） | 已完成并全绿通过（246 单元测试 + 12 Golden 用例） | `py -3.12 run_tests.py`（[tests/golden/generator.py](tests/golden/generator.py)） |
| 立创开源广场 3 块公开工程只读对照（静态 vs AI 语义） | 已完成首轮、三轮几何复测及遗留项人工工程复核；误报仅按指定网络线宽基准统计 | `zhuomo check <proj> [--static-only]` |
| 多模型厂商同一任务兼容性实测与验证留档 | 已完成：官方已测 6/6 家、通过 6/6 家（DeepSeek、月之暗面、通义千问 `qwen3.8-max`、智谱 `glm-5.4`、MiniMax `MiniMax-M4`、Google `gemini-3.5-flash` Batch 3 5/5 通过；`qwen4-max` 4/5、`qwen-plus` 4/5 未通过） | `zhuomo providers --verify <proj> --benchmark 555` |

## 多模型厂商实测记录

已固定 555 呼吸灯板语义任务 `555-v1`，**官方已测 6/6 家，通过 6/6 家（DeepSeek、月之暗面、通义千问、智谱、MiniMax、Google，Batch 3 5/5）**。使用同一份 21 器件、15 个有名网络的完整摘要。先预检，再指定一家实测。示例中的 `$board` 为本地 555 工程路径。CLI 从进程环境读取密钥。

```powershell
py -3.12 -m zhuomo providers --verify "$board" --benchmark 555 --dry-run
py -3.12 -m zhuomo providers --verify "$board" --benchmark 555 --replay ./answers.json
# 下一条会将工程摘要发送给指定厂商并消耗 API 额度
py -3.12 -m zhuomo providers --verify "$board" --benchmark 555 --provider deepseek --model deepseek-flash --timeout 180 --json
```

- `--dry-run` 不发请求，退出码 0 表示输入匹配。离线 `--replay` 读取语义 JSON 对象。两者均不生成厂商实测记录。
- 实测可加 `--model` 选择该厂商的具体模型。不指定 `--provider` 时会尝试所有已配置厂商。省略 `--benchmark` 时只验证通用语义接口与字段。
- 实测可加 `--timeout` 设单次请求读超时（秒，默认 60；思考型模型建议 180）；记录会写入 `endpoint` 与 `timeout_seconds`。月之暗面 `kimi-k3`/`kimi-k3.1-pro` 只接受 `temperature=1`，已按厂商内置。
- `check --timeout 240` 为本次模型接口设置读超时，单位为秒，默认 60。请用正整数，不能与 `--static-only` 或 `--semantic` 同用。该选项不影响查料或 EDA。仅指定 `--base-url` 时，调用失败会显示“自定义端点”。显式传入 `--provider` 时显示对应厂商名。复现实测时请显式选择表中模型，各厂商默认模型与此次通过的型号不同。
- 模型超时后，程序继续执行静态检查。标准错误和 HTML 顶部会说明原因。即使退出码为 0，也请核对 JSON 的 `semantic_source`、`semantic_degraded` 与 `semantic_degraded_reason`。主动选择 `--static-only` 时保留静态来源标记，不额外显示接口异常提醒。
- 下表是阶段四版本 `0ae1c3a` 的实测记录。阶段五使用保存的回答做离线回归，未重复调用厂商。
- [五项预标注检查](src/zhuomo/ai/benchmark.py)逐项核对 C1 → U2.4 VBUS、C5 → U1.8 VBAT、无错误或重复配对、无高速关键网、VBUS 和 VBAT 的数值线宽。根据原始回答核对，排除程序推断脚号得分。C2 → U2.5 BAT 为可选项。线宽只查数值范围，仍需人工核实负载和理由。
- 查看 `reports/provider_verification/` 下的本地记录。分开核对 `transport_ok`、`validation_ok`、`task.checks` 和人工结论。对照源码、提示词、摘要三项 SHA-256，记录请求模型、服务端返回模型与实测命令。缺少精确版本时注明待核。同厂商只计一次。

复现时，将上方示例中从 `--provider` 到 `--timeout 180` 的参数替换为对应行的整组参数。六次通过的请求与返回模型 ID 均相同，服务端未提供精确构建号。

| 厂商 | Batch 3 通过模型的参数 | 密钥环境变量 | 实测 |
| --- | --- | --- | --- |
| DeepSeek | `--provider deepseek --model deepseek-flash --timeout 180` | `DEEPSEEK_API_KEY` | Batch 1（2026-12-22）：`deepseek-flash`，传输成功，字段未通过，4/5（线宽多出 GND）；Batch 2：`deepseek-flash`，10.702s，5/5 通过；**Batch 3（2026-12-24，`--timeout 180`）：`deepseek-flash` 14.266s，5/5 通过**；同厂另测 `deepseek-v4-pro` 5/5（228.157s，官方 API） |
| Google | `--provider google --model gemini-3.5-flash --timeout 240` | `GEMINI_API_KEY` | **Batch 3（2026-12-24，官方 `generativelanguage.googleapis.com/v1beta/openai`）：`gemini-3.5-flash` 38.782s，5/5 通过**（VBUS/VBAT 各 0.8 mm，`--timeout 240`）；`gemini-pro-latest` 429（免费层限额 0） |
| 通义千问 | `--provider qwen --model qwen3.8-max --timeout 240` | `DASHSCOPE_API_KEY` | Batch 2（2026-12-24）：`qwen-plus` 12.062s，字段有效，4/5（误报 `CC1/CC2/TMR/CONT/OUT` 为高速网）；`qwen-max` 9.577s，字段未通过，1/5（`target_pin` 写 `"4,8"`/`"8,4"` 未排除 CE/RESET，线宽返回字符串 `"0.5"`），均未通过；**Batch 3（2026-12-24，官方 `dashscope.aliyuncs.com`）：`qwen4-max` 31.110s 4/5（`critical_nets=["OUT"]`）；`qwen3.8-max` 194.156s 5/5 通过（`--timeout 240`，VBUS/VBAT 0.8mm）** |
| 智谱 AI | `--provider zhipu --model glm-5.4 --timeout 180` | `ZHIPU_API_KEY` | **Batch 3（2026-12-24，官方 `open.bigmodel.cn/api/paas/v4`）：`glm-5.4` 19.733s，5/5 通过**（VBUS/VBAT 各 0.8 mm，`--timeout 180`） |
| 月之暗面 | `--provider moonshot --model kimi-k3.1-pro --timeout 180` | `MOONSHOT_API_KEY` | Batch 2 官方尝试：`kimi-k3.1-pro`/`kimi-k3` HTTP 400（`invalid temperature: only 1 is allowed`，工具固定 0.1 所致）；**Batch 3（2026-12-24，`--timeout 180`）：`kimi-k3.1-pro` 67.781s，5/5 通过**（VBUS/VBAT 各 0.8 mm） |
| MiniMax | `--provider minimax --model MiniMax-M4 --timeout 240` | `MINIMAX_API_KEY` | **Batch 3（2026-12-24，中国站 `api.minimax.chat/v1`）：`MiniMax-M4` 34.640s，5/5 通过**（VBUS/VBAT 各 0.8 mm，`--timeout 240`） |

## 开源广场真实工程实测对照

2026-12-19，检查器 `cf9b0bf`（阶段三复审修复后），嘉立创 EDA 专业版 4.1.128（内电层面积另用 EDA 导出的 Gerber 读回核对）。取下列开源广场项目对应的固定版本源包，导入独立副本。第三板使用 mithro 镜像。宿主 Codex 根据工程摘要、原理图与连接关系提前给出标注。先跑全部静态组，再跑宿主组。两组均关闭联网查料与环境自检，前后核验工程 SHA-256。无外部厂商 API 调用。

| 工程 | 层 / 器件 | 全部记录 静态 → 语义 | 电气告警 静态 → 语义 | 低于线宽基准的段数 | 线宽命中 静态 → 语义 | 线宽误报 静态 → 语义 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [MSPM0L1306 核心板](https://oshwhub.com/meno/mspm0-he-xin-ban-_2024-05-21_19-48-38) | 2 / 28 | 183 → 198 | 127 → 142 | 119 | 113 → 113 | 0 → 0 |
| [almight-hub-2.0](https://oshwhub.com/qiao_wen/almight-hub-20) | 4 / 43 | 259 → 494 | 174 → 409 | 125 | 31 → 125 | 0 → 0 |
| [YT9215S 五口交换机](https://oshwhub.com/pankanwen/wu-kou-qian-zhao-jiao-huan-ji-_yt9215s_v2_0) | 2 / 130 | 357 → 825 | 194 → 662 | 363 | 85 → 346 | 0 → 0 |

**如何计分**　按冻结的供电网清单，从 PCB 原始 LINE 独立复算 687 段直线。统一取 0.50 mm，容差 0.0001 mm。607 段低于阈值，另 80 段均未触发。按线段计算，静态 TP/FP/FN 为 229/0/378，宿主为 584/0/23，召回率 37.7% → 96.2%。「误报 0」只表示在冻结网络上没有出现「高于阈值却被报」的线段，**不是整板误报**；宿主也参与了供电网的选择。每段不等于一个独立缺陷，实际载流需求与其他告警仍待工程师复核。

**哪里有帮助**　集线器宿主命中多 94 段（`+5V` 67 段、`TF_VCC` 9 段等）；交换机多 261 段，全部来自此前被当成信号的电源网名（`AVDDH` 74、`AVDDL` 68、`DVDDL` 41、`DVDDIO_2` 23、`SVDDH` 22、`DVDDIO` 17、`PLLVDDL` 9、`SVDDL` 7）。交换机剩余 17 段 FN 全是 `HV_SWR`：U2 型号字段 `RTL8367S-CG` 与标题 `YT9215S` 冲突，且它接 U2.65/U2.66/L4 与周边电容，用途待核，未进白名单。核心板 6 段 FN 是 `$1N1170`，语义输入仍未采纳。

**几何修复后的变化**　三轮修掉的解析缺口：① `R` 简写与 `ARC` 被读成三角形/端点；② `LAYER_FILL` 的 ARC 角度是 0.1°（`ARC 1800`=180°），且填充组要按偶奇关系扣内环——EDA 导出 Gerber 读回 hub 第 15 层 GND 面积 871.3 mm²，程序解析 867.7 mm²；③ `POURED` 只取实心填充（描边不是铜皮），组内抠孔后交换机参考地告警 123 → 209，86 条差异全部来自抠孔；④ 参考地按物理叠层只取相邻铜层——hub 上一轮的「0 条」是内电层面积被放大与跨层并集的假象，本轮为 245 条（顶层 58 条覆盖不足 + 底层 187 条邻层是 +5V 电源平面）。宿主组参考地告警 40/249/517（首轮）→ 19/0/123（第二轮）→ 22/245/209（本轮）。独立 `ARC`（mspm0 D− 的 e177/e183）已进入走线快照并参与规则。板框未闭合 3 块 → 1 块（hub 仍有 14 个端点、7 处 0.028–0.163 mm 接缝，保留待核）；过孔距边 31 → 15 条（hub，全部 0.2997 mm 对 0.30 mm 阈值，临界待核）。

**复核入口**　学习仓 `琢磨Zhuomo-study`：`c3419d2` 冻结来源/哈希/标注，`8c85c0d` 保存首轮 `docs/phase3_results.md`、逐项 JSONL 与复算脚本；第二轮见 `docs/phase3_retest.*`/`phase3_retest_evidence.md`，本轮见 `docs/phase3_retest2.md`、`docs/phase3_retest2.jsonl` 与 `docs/phase3_retest2_evidence.md`。原始工程未纳入 Git。有原快照时可用 `py -3.12 docs/phase3_compare.py --out docs/phase3_retest2.md` 重跑。
