# 当前状态

> 每回合结束前更新。接手时只读这个文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 一句话

阶段 3 已完成三块公开板的三轮修复与复测（`cf9b0bf`）：线宽基准召回 37.7% → 96.2%（宿主 584/607）；修好 R/ARC 几何、LAYER_FILL 角度 0.1° 倍率、POURED 实心填充抠孔、按叠层选相邻参考层、电源名与独立 ARC 走线。参考地 40/249/517 → 22/245/209（mspm0/hub/switch）；hub 245 条 = 顶层 58 覆盖不足 + 底层 187 邻层为 +5V；交换机 209 条为真实填充孔洞。hub 仍有板框 14 端点接缝（0.028–0.163mm）与 15 条 0.2997mm 过孔临界项，另有 `HV_SWR` 17 段、`$1N1170` 6 段待核。在 EDA 4.1.128 导出 Gerber 读回内电层面积（871.3mm² vs 程序 867.7mm²）。

**方向定调（勿偏）**：AI 负责语义与决策输入（关键网络、去耦配对、电源轨线宽、替代料排序、自然语言配置），这是本项目的不可替代部分；Python 负责几何计算、最终比较、落盘与回滚，这是防幻觉红线。无 Key 或 `--static-only` 时降级为静态正则，属**对照组**，不是产品的替代形态。

## 进度

- 2026-12-30 20:45 DSH 短路径修复 ca1bf90 验收通过。真实 Windows 8.3 临时目录下四项用例由四项失败变为全部通过。远端 CI 第 37、38 次均成功，含 README 离线演示。

- 2026-12-29 22:13 已统一 Skill 直接首检与主报告优先交付，两个宿主副本已同步。非提权 PowerShell 一次执行 2.070 秒，主报告和预览路径及互链已核对，未测 DSH 端到端开页时间。

- 2026-12-29 22:00 DSH 普通权限复测部分通过，未提权。两次启动尝试中一次实际执行，用时 2.767 秒，118 条记录和 4 项选择一致，原件哈希 7/7 未变。请求后 23.797 秒调用打开修复预览，63.015 秒结束。尚未验证 30 秒内打开主检查报告。

- 2026-12-29 已修复 DSH 首检报告目录权限阻塞。目录只因重名换名，最多尝试 5 次。源码版首检优先写工程外工作区，显式目录拒写即报错。两份本机 Skill 已同步单次命令和小板 30 秒宿主超时建议。Windows 非提权沙箱运行 STM32 首检及预览用时 1.799 秒，与 DSH 的 118 条记录、4 项选择一致。指定禁写目录 1.813 秒退出，无残留。计时仅含沙箱与命令。

- 2026-12-29 DSH 试用结果一致，首检交付体验未通过。118 条记录、4 项预览与基线一致，7 份源文件哈希未变。从用户请求到调用打开报告耗时 21 分 24 秒，其中单次授权等待约 5 分 05 秒，最终成功命令 3.235 秒。首要待办是受限环境中报告目录创建和快速报错。开发和视频仍暂停。

- 2026-12-29 新版检查报告可用方向键切换、按丝印直达修复卡片、筛选勾选及导出。写入支持 --open-progress 和 HTML 自动刷新，终端每 5 秒反馈。STM32 隔离副本两轮 39.38 / 21.49 秒，原生 DRC 各 0→0，均已撤销。耗时波动，未承诺固定提速。纯练习报告在 `%LOCALAPPDATA%/Zhuomo/reports/ux-accept-5rjvhfb_/琢磨-离线体验/`。

- 2026-12-29 增加按文字朝向的二维网格搜索，保留原朝向。STM32 独立副本 4/4 项移位成功，PB12 右移 0.50、上移 0.90 mm，距过孔 0.157 mm。原生 DRC 0→0，撤销后 7 个文件按字节还原。对比图新增估算净距。证据在 `%LOCALAPPDATA%/Zhuomo/reports/silk-grid-4_ojbwje/`。

- 2026-12-29 STM32 隔离副本两轮实测通过。单选 C13、批量 C13/PD8/PC2，丝印告警分别 4→3、4→1，PB12 无合适空位。两次写入并撤销后各 7/7 个工程文件逐字节还原，全部 118 条记录复现。原生 DRC 共 7 次均为 0。原工程只读，原理图缺组仍待核。证据在 `%LOCALAPPDATA%/Zhuomo/reports/stm32-accept-4pal_rbu/`。

- 2026-12-29 逐项修复与撤销已在源码版实现。首检按 `preview.scope` 限制范围。仅有可定位缺组问题且板框可核时允许选中丝印平移，写入强制原生 DRC。`fix --selection` 复算选择，不匹配停止。`undo` 先预览，绑定指纹才恢复本批 PCB。两份宿主说明已同步，旧包未更新。

- 2026-12-29 器件默认值与两端同网检查完成。按 PCB 实例、同器件原理图实例、DEVICE 默认值顺序取值，主动清空、冲突或公式不猜测。首检摘要标注 value_source。新增只读 ELEC_PASSIVE_SAME_NET 和双焊盘定位，现有 14 条规则。`zhuomo start --demo` 生成 5 器件、11 焊盘练习板及 1 项丝印修复预览。合成练习板无需用户 PCB 或模型 Key。实板仅作回归，本轮未运行原生 DRC、未改工程、未重建 Windows 包。

- 2026-12-28 阶段 6.7 STM32F04VET6_copy 验收阻断。原生 PCB DRC 为 0，官方格式校验复现两页原理图 11+19 项缺组。24 条有同端点有效线，6 条待优先核实。客户端临时会话前后仅 .eprj3 描述文件变动，指纹 fe4ce6ba → 6547b78e，复检 117 条相同。未执行修复。见学习仓第 38 号。

- 2026-12-28 阶段 6.6 丝印与电气修复验收。主仓 1f33e30 工作区。13 条规则。报告按原锚点和旋转显示位号与独立文字，`#silk` 直达定位，支持同尺度移位对照。`check --quick --preview` 遇到只读或连接待核只显示几何示意，`blocked` 仍禁止写入。STM32 与 ESP32 共 6 条均已验证聚焦和重叠高亮，5 条有示意，PB12 需人工调整。两份本机 Skill 已同步，未重打 Windows 包。
- 同轮解决前次 5V 漏检。精确网络名优先，存在大小写冲突时分开检查并提示，0.8/1.0 mm 各 6 个种子均为 10/11 条（包含 3 条新增极性提示）。`ELEC_CAP_POLARITY` 仅按明确正脚名或可识别的一对正负标记提示，真实板 C5/C6/C7 待核，C3 未报。学习仓第 37 号记录验收范围。

- 2026-12-28 第 03 组陌生板部分通过。语义校验对 `5V in` 与 `5V IN` 的取舍随进程种子改变。1.0 mm 测试阈值复现 7/18 条，优先修复。电容极性风险未进入规则，见学习仓第 36 号。

- 2026-12-28 阶段 6.6 本机首检通过。`check <工程> --quick --preview --json` 输出分组板图、可复用摘要、计划与跳过数。深度复用加 `--semantic` 和 `--expect-source`。单板明文 .epro2 只读，其他封装须从指定原工程另存。两页原理图 11+19 条悬空导线组已标出并限制修复。两份宿主 Skill 已同步。旧 Windows 包尚未重建。学习仓第 34 号记录实测和试用清单。

- 2026-12-27 复核 DSH 的 pilot02 自制页面。U1.4 实为 VCC_3V3，70/70 焊盘网络与摘要一致，撤销接地误报。首份清单至内置预览约 33 秒，至自制页面约 10 分 33 秒。复用语义离线重跑 check 为 0.878 秒，未跑原生 DRC。
- 2026-12-27 补记朋友试用包准备已暂停，脚本及说明仍在本地，未分发。

- 2026-12-26 阶段 6.4 已由 DSH 验收通过（`02307b4` / 学习仓 `b1f8118`）。阶段 6.5 首轮完成 Windows x64 试用包、离线首检及 Codex / Claude Code 当前用户安装。`dist/windows/Zhuomo.exe` 和 ZIP 为本机未签名产物。隔离用户目录下样板生成用时 2.00 秒，主机双击入口启动测试正常。两宿主安装、重装、保留自定义文件及模拟宿主输入通过。236 单测与 12 Golden 通过。尚需全新机器和真实宿主加载体验，见学习仓第 33 号。

- 2026-12-26 阶段 6.4 首轮实现（基于 `45a6d0a`，学习仓第 32 号）。`check --html` 支持前三项、图元高亮、供电和地线路径、线宽组与端点示例，`fix --html` 支持独立预览和写后对比。230 项单测、12 个 Golden 和 Chrome 五档宽度验收通过。样板只读，写入与注入回滚均用临时合成板，未运行原生 DRC。主仓 `.tmp/phase64/board.html` 可点选第 3 项查看 C3。待 DSH 独立复核。

- 2026-12-26 阶段 6.3 首轮已通过 DSH 审核及 Codex 复验（实现 `50843d5`，审核确认 `45a6d0a`）。重新运行 218 项单测和 12 个 Golden 均通过，第二板三条路径的原始图元顺序及五组阈值下的线宽分组一致。下一步进入 6.4，先点选 C3.1 → U2.8 高亮 4 段，再区分 VBUS 端到端 7 段与全网 14 段。

- 2026-12-26 阶段 6.3 首轮（基于 `53bc11c`，学习仓第 31 号）。`summary --all-pins --json` 在第二板覆盖 70 个焊盘，恢复两处 CC 的 NC 证据并列出 I²C 端点。`path` 得顶层 15.78407、6.10865、51.18880 mm，第一板跨层路径保留待核。`check` 将 26 条线宽提示归为 14 + 12，明细不变。两板默认摘要与静态结果、555 默认摘要未变。218 单测及 12 Golden 通过。两份本机 Skill 指引已同步。待 DSH 独立复核，后续接路径高亮与跨类别排序。

- 2026-12-26 阶段 6.2 第二板（`9112c85`，学习仓第 29 号）。预设问题在前三项命中 A 3/3、B 2/3，完整答复均 3/3。B 保留 14 段 VBUS 证据并提出 C3 去耦路径风险。31 条宿主结果换副本回放一致。CC 空脚在摘要中缺失，路径仍由 Agent 临时计算。下一步优先验证这两项和同网合并，不据单板宣称增益。
- 2026-12-26 DSH 已复核 `9112c85`，两项 P0 关闭。Codex 重跑 25 项定向测试并核对冻结副本，剩余 37 条的规则、对象和消息均与原证据一致。第二块板的增益尚未验证。
- 2026-12-25 阶段 6.2 试跑修复（基于 `d5d87a8`）。同板静态 51 → 37，Q1 三脚恢复，11 个库料号转候选，其他 37 条对象保持不变。仅两项修复预览操作为空。输入电源网 VIN_RAW_5V 在手工语义回放中已采纳，555 基准摘要不变。209 项测试和 12 个 Golden 通过，详见学习仓第 28 号报告。未重跑模型，下一对使用新板并保存工具轨迹与完整语义输入。
- 2026-12-25 阶段 6.2 首对只读试跑（`940121b`，学习仓第 27 号报告）。官方 Skill 与加装组前三类线索相同，均量得 C3.1 至 U3.4 为 28.24 mm。B 额外长度由 Agent 结合 Python 取得，尚不能归因于产品。静态复核 11 个实例有库料号但报缺号、Q1 三脚未解析引发 3 条悬空误报。优先补 DEVICE/META 解析及真缺失反例。未改板、未做原生 DRC，未开展正式多板盲评。
- 2026-12-25 阶段 6.1 对照（`940121b`）。写入保护 17 项回归通过。临时记录验证表明 `verify_untouched_records` 能识别非目标增删改，但对已允许记录整体豁免，不能单独验收字段范围。完整移孔另有网络检查。下一步先盲测相同宿主与官方 CLI Skill 加装琢磨前后的收益，见学习仓第 26 号报告。本轮未执行真实写入或原生 DRC。
- 2026-12-25 宿主检查复验。已安装 CLI 的环境中，模型接口 0/6 配置，555 板宿主输入无降级，C1 → U2.4 VCC 得 10.54 mm，误选同网 U2.8 CE 会被过滤。此对照只验证语义校验与测距，尚未对照同一 Agent 单独使用时的表现。

- 2026-12-25 DSH 复核修复版 `3973e84` 通过（主仓 `bda0acd`，学习仓 `d6cea69`）。本轮离线复算六组与 DSH 一致。负责人试用仍待本人确认，见学习仓 24 号清单第 69 行。

- 2026-12-25 阶段 5.5 技术验收通过，待负责人试用。DSH 与 Antigravity 于 12 月 24 日分别审计 `1e559ae` 和复查 Edge 交互。Codex 复现并修复窄屏点选线宽定位点后页面跳回列表的问题，在 Chrome 的 320、390、850、851、1366 px 五档宽度复测通过。六组下载复检共得到 3、25、26、48、25、48 条，10 组无效输入全部拒绝。试用请打开本机 `.tmp/acceptance55/initial.html`，旧 HTML 不含修复。实测证据及负责人步骤见学习仓 24 号文档。

- 2026-12-24 阶段 5.1–5.4 已实现。`check --html` 可逐网预览电源线宽，保留原 `--semantic` 或显式 `--static-only` 再用 `--review` 离线重算。Chrome 离线导出 555 板四组决定，Python 重算为 3、25、26、48 条，45 段均能定位，3 条去耦逐项不变。输入及原始报告哈希不变。学习仓 24 号记录给出复现步骤。未修改提示词或重测厂商。在线生成的报告仅可预览。

- 2026-12-24 学习仓 23 号计划评审。用现有 `check --semantic -` 离线检查 555 原板，VBUS/VBAT 分别设为 0.5/0.5、0.8/0.5、0.5/0.8、0.8/0.8 mm，总告警为 3、25、26、48。此处只验证 Python 规则。HTML 阈值预览、复核文件和 `--review` 仍待开发。

- 2026-12-24 复核修复。仅指定 `--base-url` 时，错误与超时提醒统一显示“自定义端点”。显式厂商、鉴权、请求地址和温度逻辑保持不变。源码哈希前缀 `dd2470da`，六份 Batch 3 回答离线回放均未降级。180 项单测、12 个 Golden 用例通过。

- 2026-12-24 阶段五第一轮。新增 `check --timeout` 和标准错误、HTML 降级提醒。修复全部跳过误报预览、零告警与筛选为空共用文案、R1 位号遮挡。177 项单测与 12 个 Golden 用例通过。阶段五源码哈希前缀 `ec5ecdde`，提示词与 555 摘要保持不变。六份历史回答离线回放均无降级。DSH 和 Antigravity 已复核首轮五项修复。

- 2026-12-24 Codex 复核 `0ae1c3a`，详见学习仓 21 号横向报告。Batch 3 共 8 份记录，7 份可评分，六家各有一个模型在 555-v1 得 5/5，另有千问 4/5 和 Google 429。离线检查同一块板，采用 0.5 mm 或 0.8 mm 阈值分别得到 3 条或 48 条告警，差额为 45 段 0.508 mm 走线。演示要区分模型建议和工程确认，显式指定已验证模型并核对降级状态。

- 2026-12-24 Codex 复核 `1fbdd0d`。累计实测 3/6 家，其中 2 家达到五项要求。Batch 3 只测了 DeepSeek 和月之暗面，两份原始回答回放均 5/5。通义两次失败来自 Batch 2。演示时请核对 `semantic_source` 和 `semantic_degraded`，`providers --timeout` 只作用于验证命令。`check` 仍用 60 秒，模拟超时后返回静态结果并正常退出。待评估检查命令超时选项。

- 2026-12-24 模拟评委验收。两次从公开仓库克隆 `4d0fd8b`，单测 169、Golden 12 均通过。离线合成板预览哈希未变，写后告警 3 → 0，阻塞跳过和注入回滚通过。[核验入口](评审快速核验入口.md)已区分安装与演示耗时，补齐虚拟环境和复检命令。待独立用户复验。Batch 2 收口后处理全部跳过时显示“仅预览”、空报告提示和 R1 标记遮字。

- 阶段：阶段 5 交付与试用准备。截止 2027-02-12，内控线 2027-01-25
- 分层包括 rules / fixer / ai / eda / reporting / cli。
- 实现程度：12 条检查规则、5 类自动修复、5 道安全保险（dry-run / 备份 / 局部退让 / 零差异校验 / DRC 恶化回滚）
- 远程仓库：公开仓 https://github.com/YS-makera/zhuomo （2026-12-14 建成，首批 14 条提交已推送）
- 最新提交：以 `git log -1 --oneline` 为准（本文件随提交更新，哈希会自指）；2026-12-14 建仓推送时为 `02d2d1e`

## 测试基线

- 2026-12-30 20:45 1e24dc1 真实短路径全量回归，py -3.12 -B -X utf8 run_tests.py 输出 Ran 289 tests in 19.984s，OK，Cases: 12，Clean-board False Positives: 0，Defect Recall: 100.0%，All Exact Match: True，exit=0。

- 2026-12-29 22:13 py -3.12 -X utf8 -B run_tests.py 输出 Ran 289 tests in 13.623s，OK，Cases: 12，Clean-board False Positives: 0，Defect Recall: 100.0%，All Exact Match: True，exit=0。 STM32 对比 118 条记录和 4 项选择一致，7/7 文件哈希未变。

- 2026-12-29 py -3.12 -X utf8 -B run_tests.py 输出 Ran 289 tests in 15.335s，OK，Cases: 12，Clean-board False Positives: 0，Defect Recall: 100.0%，All Exact Match: True，exit=0。 首检专项 18 项通过，原工程 7/7 哈希一致。

- 2026-12-29 py -3.12 -B run_tests.py 输出 Ran 281 tests in 13.173s，OK，Cases: 12，Clean-board False Positives: 0，Defect Recall: 100.0%，All Exact Match: True，exit=0。

- 2026-12-29 py -3.12 -B run_tests.py 输出 Ran 275 tests in 13.925s，OK，Cases: 12，Clean-board False Positives: 0，Defect Recall: 100.0%，All Exact Match: True，exit=0。

- 2026-12-29 py -3.12 -B run_tests.py 实测 Ran 272 tests in 30.723s，OK，Cases: 12，Clean-board False Positives: 0，Defect Recall: 100.0%，All Exact Match: True，exit=0。 Chrome 导出单项并复核通过。真实样本只读 3 项可选、1 项跳过，合成板验证写入和撤销，原生 DRC 使用测试替身。

- 2026-12-29 `py -3.12 -B run_tests.py` 输出 `Ran 261 tests in 10.194s`、`OK`、`Cases: 12`、`Clean-board False Positives: 0`、`Defect Recall: 100.0%`、`All Exact Match: True`，退出 0。Chrome 已读到练习板两个高亮焊盘的 1/GND、2/GND 标注。

- 2026-12-28 本轮 `py -3.12 -B run_tests.py` 输出 `Ran 253 tests in 11.772s`、`OK`、`Cases: 12`、`Clean-board False Positives: 0`、`Defect Recall: 100.0%`、`All Exact Match: True`，退出 0。写入与回滚仅在测试工程验证，未执行原生 DRC。

```text
py -3.12 run_tests.py
Ran 246 tests ... OK
Cases: 12 / TP 15 / FP 0 / FN 0 / Clean-board False Positives: 0 / Defect Recall: 100.0% / All Exact Match: True
```

以 2026-12-28 阶段 6.6 回归为当前基线。首检入口为 check --quick，普通交互报告仍可用 check --html。providers 默认只验证字段与连接。加 `--benchmark 555` 可核对五项预标注，仍需单独人工复核。

## 已完成

**2026-12-24 19:39 Google Gemini 官方 API Batch 3 实测（`gemini-3.5-flash` 5/5，官方 6/6 完成）**。用用户提供的 AI Studio Key（`https://generativelanguage.googleapis.com/v1beta/openai`）：先试 `gemini-pro-latest` → HTTP 429（免费层 `generate_content_free_tier_input_token_count` 限额 0，模型 gemini-3.1-pro）；`gemini-2.5-flash` 直接请求 404（已不对新用户开放）；换 `gemini-3.5-flash` → `ok=true`、38.782s、`critical_nets=[]`、C1→U2.4、C5→U1.8、C2→U2.5、VBUS/VBAT 各 0.8 mm、`timeout_seconds=240`；记录 `google_20261224_193910_892973.json`。官方口径：已测 6/6 家、通过 6/6 家。Key 仅在进程内/临时文件使用，用后删除，未写入仓库与日志。

**2026-12-24 19:30 MiniMax 官方 API Batch 3 实测（`MiniMax-M4` 5/5，官方通过 5/6）**。用用户提供的 Key 在中国站 `https://api.minimax.chat/v1`（默认 endpoint；`api.minimaxi.com` / `api.minimax.cn` 同样可用，`api.minimax.io` 返回 401）测 `MiniMax-M4`：`ok=true`、34.640s、`critical_nets=[]`、C1→U2.4、C5→U1.8、C2→U2.5、VBUS/VBAT 各 0.8 mm、`timeout_seconds=240`；记录 `minimax_20261224_193015_688582.json`。官方口径：已测/通过 5/6，仅 Google 未测。Key 仅在进程内/临时文件使用，用后删除，未写入仓库与日志。

**2026-12-24 19:17 智谱官方 API Batch 3 实测（`glm-5.4` 5/5，官方通过 4/6）**。用用户提供的 BigModel Key 在官方端点 `https://open.bigmodel.cn/api/paas/v4` 上测 `glm-5.4`：`mode=live`、`transport_ok=true`、`validation_ok=true`、`ok=true`、19.733s，`critical_nets=[]`，C1→U2.4、C5→U1.8、C2→U2.5 配对正确，VBUS/VBAT 各 0.8 mm，`timeout_seconds=180`；记录 `zhipu_20261224_191758_956633.json`。官方口径：已测 4/6 家、通过 4/6 家；剩 MiniMax / Google 未测。Key 仅在进程内/临时文件使用，用后删除，未写入仓库与日志。

**2026-12-24 19:03 通义千问官方 API Batch 3 复测（`qwen3.8-max` 5/5，官方通过 3/6）**。用用户重新加载的官方 Key（`https://dashscope.aliyuncs.com/compatible-mode/v1`）在 Batch 3（`source_sha256=6ebeebb1…`，提示词/摘要同前）测两个模型：`qwen4-max` 31.110s、4/5（`critical_nets=["OUT"]`，notes 自述无高速网却列 OUT，未通过）；`qwen3.8-max` 194.156s、5/5、`ok=true`（`--timeout 240`，VBUS/VBAT 0.8mm，记录 `qwen_20261224_190232_162157.json`），复核通过。官方口径：已测 3/6 家、通过 3/6 家（DeepSeek、月之暗面、通义千问）；Batch 3 本批 3 家均至少一个模型 5/5。Key 仅在进程内/临时文件使用，用后删除，未写入仓库与日志。

**2026-12-24 18:11 按 Codex 复核修正 P2 文档问题**。`README.md` 的「Batch 2 实测进行中」改 Batch 3；`qwen-plus` 耗时由 12.862s 更正为记录里的 12.062s（学习仓 `docs/phase4_555.md` 两处同步）；README 增加 `check` 现用 60 秒读超时、超时降级 `semantic_source=static` 的说明；学习仓 19 号「沿用 Batch 2」改 Batch 3、`endpoint`/`timeout_seconds` 已落地说明；02/08 区分累计 3/6 家与当前 Batch 3 2 家。`check` 的 `--timeout` 与降级回归留到下一个代码批次（见「下一步」）。

**2026-12-24 17:53 月之暗面官方实测与 Batch 3（已测 3/6、通过 2/6）**。月之暗面官方 API 的 `kimi-k3` / `kimi-k3.1-pro` 只接受 `temperature=1`（Batch 2 默认 0.1 返回 HTTP 400 `invalid temperature: only 1 is allowed`），思考型响应 76 秒也超过默认 60 秒读超时。改 `ProviderSpec.temperature`（仅 moonshot 设 1.0，其余 0.1 不变）、`chat_json` 按厂商默认、`verify_provider` 增 `timeout_seconds` 并写入记录 `endpoint`/`timeout_seconds`、`providers --verify` 增 `--timeout`（默认 60）后另起 Batch 3（`source_sha256=6ebeebb1…`，提示词 `716ee99d…` 与摘要 `192e8ef7…` 未变）：`kimi-k3.1-pro` 67.781s 5/5、`deepseek-flash` 14.266s 5/5，均 `ok=true`、字段有效，DSH 复核通过。`run_tests.py` 170 tests OK + Golden 12/15/0/0（新增 1 项温度/记录字段测试）。

**2026-12-24 17:40 公开修订版 `fa296a3` 新克隆复现（通过）**。从 GitHub 新克隆到临时目录，按 README 虚拟环境命令：`pip install -e .` 后 `run_tests.py` → Ran 169 tests / OK、Golden 12/15/0/0、exit 0（11.3 秒）；造板 → check 3 条 → 预览哈希不变（`ED865E7A…31E3`）→ `--apply --no-drc` 3 项 applied、`untouched_verified=true` → 复检 0 条，PCB 变为 `1DC35D06…93F4`，`fix_log.json`/`.zhuomo_backups` 生成。clone 30.45s、venv+pip 16.52s。仍缺官方厂商 Key、外部未参与开发试用者复验仍待。

**2026-12-24 17:37 复核 Codex 模拟评委验收（通过）**。独立复现：合成板 check 3 条（MFG_SILKSCREEN_OVERLAP / MFG_VIA_TO_EDGE / ELEC_DANGLING_NET）→ 预览哈希不变 → `--apply` 后 3 项 applied、`untouched_verified=true`、复检 0 条；PCB SHA-256 `ed865e7ad4689535…`→`1dc35d06374ab73d…` 与 20 号记录一致；`blocked_by_track` 案例 skipped 且 PCB 不变；`run_tests.py` 169 OK；CI run 51543427572 `conclusion=success`、`head_sha=4d0fd8b7f5`。提醒：外部未参与开发试用者复验仍待；本会话仍无官方 `DASHSCOPE_API_KEY` 与各厂官方 Key；20 号列出的 3 个 P1 代码项等 Batch 2 收口后处理。已推送 `dffa09c`。

**2026-12-24 16:13 采纳 Antigravity 对网关补充测试的方向审查**。认可纠偏：① 停止经百炼 Token Plan 网关继续向 `reports/provider_verification/` 刷模型（官方通过数仍 1/6，网关调用对通过数贡献为 0）；② 网关 JSON 含 `provider=zhipu/qwen/…, ok=true` 但无 `endpoint`/`timeout` 字段，已在学习仓 `docs/phase4_555.md` 该节加「证据隔离」说明，并从 README 删掉不可复现的网关说明段；③ Batch 2 官方实测收口前不改 `.py`（`--timeout`/`endpoint` 留待后补，避免改 `source_sha256` 开 Batch 3）；④ 本会话环境、用户/机器环境变量与 DSH 凭据里都没有官方 `DASHSCOPE_API_KEY`（只有 Token Plan 网关 key），官方通义新模型复测需用户注入官方 Key。

**2026-12-24 16:06 继续测试：网关第二批 + DeepSeek 官方另测**。网关补充（非官方 API，不计通过数）：`qwen3.8-max` 默认 60s 读超时失败、放宽到 180s 后 **5/5**（165.469s）；`glm-5.3-prime` **5/5**（45.062s）；`kimi-k3`、`kimi/kimi-k3.1-pro`、`MiniMax/MiniMax-M2.1` 等 HTTP 400。DeepSeek 官方 API 同厂另测 `deepseek-v4-pro` **5/5**（228.157s，`VBUS/VBAT 0.6mm`，记录 `reports/provider_verification/deepseek_20261224_160427_694015.json`）。观察：`OpenAICompatClient` 默认 60 秒读超时会截断思考型模型，建议加可配置 `--timeout`。官方口径仍为已测 2/6 家、通过 1/6 家。明细见学习仓 `docs/phase4_555.md`。

**2026-12-24 15:43 网关补充 Batch 2 实测（非官方 API，不计通过家数）**。本机没有智谱/月之暗面/MiniMax/Google 官方 Key，只有百炼 Token Plan 网关（`QWEN_TOKEN_PLAN_CN_API_KEY`）；进程内把各 provider 的 base URL 临时指向 `https://maas.qianwenaiapi.com/compatible-mode/v1`（不改代码、判分、提示词；同 Batch 2 哈希 `39b67e10…`/`716ee99d…`/`192e8ef7…`）：`qwen4-max` 5/5（29.452s）、`glm-5.4` 5/5（30.186s）、`kimi-k2.7-code` 5/5（27.625s），均 `validation_ok=true`、`ok=true`；`kimi-k2.6` 4/5（rails 多列 10 条信号网）、`MiniMax-M2.5` 2/5（C2→U1.8 错配等）、`kimi-k3.1-pro` 与 5 个 `MiniMax/*` id HTTP 400、`qwen3.8-max` 60s 超时。官方口径仍为「已测 2/6 家、通过 1/6 家」。证据在 `reports/provider_verification/`，明细见学习仓 `docs/phase4_555.md`。

**2026-12-24 15:33 通义千问 `qwen-max` Batch 2 另测（1/5 未通过，已测 2/6 家、通过 1/6 家）**。耗时 9.577 秒，三项哈希与 Batch 2 一致，记录 `reports/provider_verification/qwen_20261224_153346_236952.json`。`transport_ok=true`、`validation_ok=false`、`ok=false`，仅 `critical_nets=[]` 正确：模型未排除 CE(pin8) 与 RESET(pin4)，将 `target_pin` 写成 `"4,8"` / `"8,4"` 致 3 组配对全部被拒，且线宽返回字符串 `"0.5"` 而非 JSON 数值。留档不计通过。

**2026-12-24 15:25 通义千问 `qwen-plus` Batch 2 实测（4/5 未通过，已测 2/6 家、通过 1/6 家）**。`providers --verify … --provider qwen --model qwen-plus --benchmark 555 --json`：`mode=live`、`transport_ok=true`、`validation_ok=true`、`ok=false`，12.862 秒，返回 `qwen-plus`（未给构建号）；三项哈希与 Batch 2 一致（`39b67e10…`/`716ee99d…`/`192e8ef7…`）；记录 `reports/provider_verification/qwen_20261224_152540_555429.json`。C1→U2.4、C5→U1.8、C2→U2.5 配对及 `VBUS/VBAT: 0.5 mm`（不含 GND）全对；唯一失分项为 `critical_nets=["CC1","CC2","TMR","CONT","OUT"]`（原始 `notes` 误将 USB-C 低速配置脚 `CC1/CC2` 当成 90 Ω 差分高速线，并误把 555 低频信号当高速关键网）。属模型硬件认知错误，保留失败记录、不放宽判分。

**2026-12-22 21:36 DeepSeek Batch 2 复测通过（5/5，已测 1/6 家、通过 1/6 家）**。`providers --verify … --provider deepseek --model deepseek-flash --benchmark 555 --json`：`mode=live`、`transport_ok=true`、`validation_ok=true`、`ok=true`，五项 checks 全 true，10.702 秒，返回 `deepseek-flash`（未给构建号）；`source_sha256=39b67e10…`、`prompt_sha256=716ee99d…`、`summary_sha256=192e8ef7…`；记录 `reports/provider_verification/deepseek_20261222_213642_877269.json`。DSH 复核：C1→U2.4 VCC(VBUS)、C5→U1.8 VDD(VBAT) 与板上引脚一致；C2→U2.5 BAT 为允许候选；CE(pin8)/RESET(pin4) 已排除；VBUS/VBAT 各 0.8 mm 并写明 1oz / 0.5–0.6A 假设。Batch 1 的 4/5 留档。另：GitHub 仓库 About 简介已去掉 `【开发中 Pre-alpha】` 前缀（API PATCH 200）。

**2026-12-22 21:28 主仓门面升级、GitHub Actions CI 与评审快速核验入口（未改 `.py`，Batch 2 哈希不变）**。新增 `.github/workflows/ci.yml`（`windows-latest` Python 3.12 自动跑 `run_tests.py` 与 README 3 分钟离线演示）、`docs/评审快速核验入口.md`、`docs/assets/html-diff-555.png` 与 `docs/assets/html-review-555.png`（由 555 离线 HTML 交互报告实拍生成，无本机路径泄露）；更新 `README.md` 撤掉 `Pre-alpha` 劝退标签、改为诚实 Public Beta 状态卡，首屏嵌入双图与 CI/测试徽章并链接评审核验入口。实测 `169 tests OK` + Golden `12/15/0/0`、`ci.yml` YAML 解析通过、本地 CI 离线演示 `check/fix` 均 `exit 0`（HTML 10,559 B）、Batch 2 三项哈希（`39b67e10…`/`716ee99d…`/`192e8ef7…`）全部保持一致。

**2026-12-22 21:17 阶段四 555 首测与 Batch 2 修复复审（通过）**。169 测试 OK、Golden 12/15/0/0；离线 dry-run 的 source/prompt/summary 哈希与 Batch 2 表一致（39b67e10…/716ee99d…/192e8ef7…）；555 摘要 21 器件 15 网，电源轨只 VBUS/VBAT；提示词新增地网契约且不泄题、判分未放宽；回放/预检 `ok=false`、通过数仍 0/6。路线判断：补契约 + 另起 Batch 2 正确。提醒：默认模型仍为 `deepseek-chat`（官方现列 `deepseek-flash`/`deepseek-v4-pro`）、rails 严格键集、`dropped_count>0` 即字段判否、16 号榜单为估算。详见学习仓 `17-阶段四首测与Batch2提示词修复复审.md`。

**2026-12-22 阶段 4 Batch 2 提示词契约明确**。`src/zhuomo/ai/semantic.py` 的 `SEMANTIC_PROMPT` 第 3 条明确规定 `power_rail_min_width_mm` 仅列正/负供电电源轨、不包含 `GND`/`VSS` 等地网（地网铺铜或回流建议写入 `notes`），未改动 `benchmark.py` 五项判分标准；`tests/test_provider_benchmark.py` 新增提示词地网契约与不泄题断言测试。169 项单测与 Golden 12/15/0/0 全绿。新批次哈希：`source_sha256=39b67e10...`、`prompt_sha256=716ee99d...`、`summary_sha256=192e8ef7...`（摘要未变）。保留 Batch 1 的 DeepSeek `4/5` 原始记录，Batch 2 尚无厂商实测（0/6 通过）。

**2026-12-22 DeepSeek 555-v1 首测**。实测 1/6 家，通过 0/6 家。用户实测请求与返回均为 deepseek-flash，18.827 秒。C1、C5 脚号正确，C2 待核不扣分。VBUS、VBAT 均返回 0.6 mm，同时返回 GND 0.8 mm，触发字段过滤和第五项失分。截图答案离线对照只移除该键后 4/5 → 5/5，不改变真实首测结论。

**2026-12-22 阶段 4 启动**。S2 已提交 c4958b3。主仓 7002c0f 新增 555-v1 固定任务、单厂商选择、离线预检与回放。固定标注、错误标注及三个空集合的回放分别为 5/5、2/5、1/5，后者字段有效但任务失败。168 项单测通过。0/6 家已配置，未发厂商请求，未确认任何厂商通过。首次实测后按学习仓 `docs/phase4_555.md` 核对服务返回版本、答案与证据。

**2026-12-20 23:07 S2 修复复审（通过）**。上一轮（未提交）`_via_pad_distance_mm` / `_via_copper_contacts` 复审：159 测试 OK、Golden 12/15/0/0、exit 0；三板 compare 1,355 行 hash 不变；学习仓 `docs/verify_remaining_fixes_555.py` 的 via/dangling/lcsc 三个场景独立复跑全 PASS（S2 过孔/焊盘写前 skip；安全过孔 1→0 且原生 DRC 0→0；孤立线 1→0 且逐字节回滚；料号 1→0 且 DRC 1→1）；hub 15 条过孔预览仍为原有跳过原因，无新增 S2 跳过。低风险说明见学习仓 `15-阶段三S2修复复审.md`；上一轮改动仍未提交。

**2026-12-20 完成后署名规则（智能体）**。`AGENTS.md` 第 5 节日志「执行者」为 `<智能体> / <工具或会话>`（写可确认的智能体标识，不写模型名）；第 9 节「完成后署名」：每个智能体完成任务后回复末尾写 `本次完成：<智能体> / <工具或会话>`。原因：模型不一定知道自己的版本号，智能体/工具标识可确认，跨 AI 协作按智能体对账。

**2026-12-20 S2 同网过孔/焊盘断连修复、555 其余三类修复原生 DRC 验证与阶段三人工工程复核**。`src/zhuomo/fixer/engine.py` 新增 `_via_pad_distance_mm` 与 `_via_copper_contacts`，在 `_move_contact_risk` 预演与写后复检中统一覆盖被移过孔与同网/未知网络/异网过孔及焊盘的接触关系（圆焊盘用解析圆距离），修补第 14 号复审 S2；`tests/test_via_contact.py` 新增同网过孔/焊盘跳过、非接触正例及写后断连/异网碰撞逐字节回滚测试，全量测试 `159 tests OK`、Golden 12/15/0/0、exit 0，三板 1,355 条与 `docs/phase3_retest2.jsonl` sha256 相同。学习仓新增 `docs/verify_remaining_fixes_555.py` 在 555 临时副本上用 EDA 4.1.128 原生 DRC 实测补齐其余三类修复（S2 同网过孔/焊盘写前跳过、安全过孔内移 `1→0` DRC `0→0`、孤立走线删除 `1→0` DRC `0→0` 及复检异常逐字节回滚、立创编号未确认退让与 `R1=C23186` 写回 `1→0` DRC `1→1` 无新增，18 会话全闭，原板 SHA256 不变），并落盘 `docs/phase3_engineering_review.md` 完成三板遗留项人工复核（确认交换机 U2 为 RTL8367S-CG/YT9215S 兼容脚位、`HV_SWR` 为内置 Buck 高压供电轨、6 颗 `C0805` 仅静态项为板级大电容误报、核心板 `$1N1170` 为 VCORE 稳压电容脚、hub 底层 187 条叠层特性及 14 端点/15 临界过孔）。

**2026-12-20 R1–R2 修复复审（通过，留 2 条低风险说明）**。独立实跑：156 测试 OK、Golden 12/15/0/0、exit 0；三板 compare 1,355 行与 `docs/phase3_retest2.jsonl` hash 相同。R1：`_via_contacts` 改同网/异网两组，移动过孔扫全部走线、静止过孔扫随动线，新增 `_pour_regions`/`_pour_contact_risk` 保留挖空并按层检查通孔；我上轮的异网过孔反例现在 `skipped`。R2：`PadSpacingRule` 改用 `same_known_net`。说明：S1 任一 `geometry_suspect` 铺铜会让整板过孔内移跳过（四块真板 0 待核）；S2 via↔via 接触不在接触集合；S3 555 原生 DRC 3→0 为 GPT 侧声明，本轮未独立复跑。详见学习仓 `14-阶段三GPT修复复审-R1R2.md`。

**2026-12-20 第 13 号 R1、R2 及铺铜漏检已修复**（0ba2341、8324ef4）。过孔内移预演和写后复检覆盖静止过孔、同层走线与填充铜区，损坏的边界或填充转待核。空白网络名不再豁免焊盘间距。555 临时副本上，异网过孔冲突在写前拦截。安全对照实际写入，EDA 4.1.128 原生 DRC 违规 3 → 0，源 PCB 字节未变。三板离线 1,355 条与基线一致。下方记录保留当时的复查结论。

**2026-12-20 21:41 再次审查（无新提交）**。主仓 HEAD `a57ebea`、学习仓 `936d28a`，均与远端一致，无新代码；`py -3.12 run_tests.py` → 151 tests OK（Golden 12/15/0/0）、三板 compare 1,355 行 hash 不变。R1（`_follower_contacts` 的异网集合不含过孔/铺铜）与 R2（`manufacturing.py:175` PadSpacing 仍用旧网名判断）复跑仍在，待修。

**2026-12-20 N1–N3 修复复审（通过，留 2 观察）**。独立复跑：151 测试 OK、Golden 12/15/0/0、exit 0；重跑三板 compare 的 1,355 行 JSONL 与 `docs/phase3_retest2.jsonl` sha256 相同。N1 的 `has_net_name`/`same_known_net` 已用于 via/随动线接触、过孔内移、孤立线删除、悬空规则；N2 改 `depends_on_outline` 规则声明；N3 开口文案注明可能缺段；O1–O3 修复仍在。观察：R1 `_follower_contacts` 的异网接触集合不含过孔（合成板实跑：旋转随动线 0.323→0.178mm 新碰异网过孔，apply 未回滚）；R2 `PadSpacingRule` 仍以真值判同网（纯空白网络名会被当同网）。详见学习仓 `13-阶段三GPT修复复审-N1N3.md`。

- 第 12 号复审 N1–N3 已修复（246c2c1、0119f5a）。未知网络禁止过孔内移和自动删线。板框不完整时，依赖板框的规则只提示待核，开口告警提示可能缺段。三板离线 1,355 条记录与基线逐条一致，合成板仅跑内置复检，原生 DRC 待验证。

**2026-12-20 O1–O3 修复**。主仓 `c4e5977` 预演随动线旋转并重读走线、焊盘与过孔的接触，偏心端点单独解释。T 接和焊盘断连在临时合成板上都已拦截，写入故障注入后按字节回滚。`4d1a3f2` 保留合法板框段，轮廓不完整时相关操作转人工核对。学习仓对照脚本已收录解析提示，三板 1,355 条记录逐项一致。此次使用内置复检，原生 DRC 联动待验证。

**2026-12-20 GPT 修复复审（通过，留 3 观察）**。独立复跑：141 测试 OK、Golden 12/15/0/0、exit 0；重跑三板 compare 的 1,355 行 JSONL 与 `docs/phase3_retest2.jsonl` sha256 相同；三块板与 555 板 parse_notes 为 0。过孔中段/圆弧接触跳过、端点跟随、写后回滚、圆弧不标可删、叠层/残缺路径待核均核过。观察项（详见学习仓 `11-阶段三GPT修复复审.md`）：① 任一板框路径残缺会 `outlines.clear()` 清掉全部合法板框，轮廓规则与填充范围检查归零，compare 收不到 parse_notes；② 写后接触只查 via↔track，随动直线旋转后与同网 T 接/焊盘的接触未复核；③ 同网直线端点落在过孔铜边而非圆心时整孔跳过（较旧版保守）。

**2026-12-20 过孔和几何复核**。`0247771` 在过孔触及同网走线中段、圆弧或端点关系不明确时跳过内移，写后重读接触关系，断连回滚。孤立走线沿圆弧采样查询，圆弧仅提示。`fa3081c` 将缺失或重复的多层叠层顺序转为待核，残缺路径给出解析提示，避免按残缺板框内移或将破损孔洞当成实心铜。临时合成板通过 CLI 预览及内置复检写入，原生 DRC 尚待专项验证。三板复跑与学习仓 `docs/phase3_retest2.jsonl` 1,355 条逐项一致。

**2026-12-19 复审修复（第三轮复测）**。按《10-阶段三DeepSeek修复复审》修了 4 处：① `LAYER_FILL` 的 ARC 角度按 0.1°（`ARC 1800`=180°）解析，组内按偶奇扣内环；EDA 导出 Gerber 读回 hub 第 15 层 GND 面积 871.3mm²，程序 867.7mm²，误读时 258,892mm²。② `POURED` 仅取实心填充（`fill=true`），组内偶奇抠孔后再并组：交换机参考地 123→209，86 条差异全部来自抠孔（A 含描边=123、B 只实心不抠孔=123、C 只实心抠孔=209）。③ 参考层按 `LAYER_PHYS` 的 zIndex 取相邻铜层（hub `[1,15,16,2]`）：hub 参考地 0→245（顶层 58 覆盖不足 + 底层 187 邻层为 +5V）。④ 独立 `ARC` 走线（mspm0 e177/e183）按折线进入快照并接入规则/修复/HTML；截断路径不再 `IndexError`；填充越界标 `geometry_suspect` 并入复核提示。主仓 `cf9b0bf`、130 项测试全绿（Golden 12 例不变）；学习仓 `docs/phase3_retest2.*` + `phase3_retest2_evidence.md`。三板电气：mspm0 127→142、hub 174→409、switch 194→662；线宽计分不变（584/607，96.2%）。

**2026-12-19 三板复核修复与复测**。按《阶段三-DeepSeek修复任务单》修了三处会污染数字的问题：① `_parse_poly_paths` 支持 `R` 矩形（含圆角/旋转）、`ARC/CARC`、`C`、`CIRCLE` 与多子路径，板框/覆铜不再退化成 3 点三角形；② 解析 `POURED.pourFill`（10 mil 单位）与 `LAYER_FILL` 内电层，`ELEC_CRITICAL_REF_GND` 用实际填充评估、仅边界时文案标注近似、metadata 带 `reference_basis/reference_layers/pending`；③ `_SUPPLY_DOMAIN_RE` 支持 H/L 后缀、`IO_2`、SVDD/PLLVDD 等域前缀，仍拒 `VDD_EN` 等控制名。主仓代码 `5d83eb9`、122 项测试全绿；学习仓 `docs/phase3_retest.md` + `phase3_retest_evidence.md`。首轮 → 复测（静态 → 语义）：mspm0 198→217 变 183→195；hub 272→514 变 152→249；switch 339→873 变 357→739。线宽 102/363 → 346/363，剩余 17 段均为 `HV_SWR`。参考地 40/249/517 → 19/0/123。板框未闭合 3→1（hub 14 端点），过孔距边 31→15（均 0.2997mm）。未改规则配置，未调用厂商 API。

**2026-12-19 三板对照**。学习仓 `c3419d2` 先冻结标注，`8c85c0d` 保存脚本与逐项证据。主仓 `3d4acd0` 跑静态、宿主两组。选定供电网 687 段，按统一线宽基准 TP/FP/FN 从 229/0/378 到 340/0/267，电气告警从 487 到 1282。供电候选与宿主标注同源，未判整板误报。详见 [README](../README.md#开源广场真实工程实测对照)。未调用厂商 API。

**2026-12-18 DRC 专项复核**。以下旧记录中的完整字段比较和只比身份均已被本次逻辑替代。当前先匹配对象、规则、层、网络与重复次数，再比较同组间距不足量。坐标漂移不触发回滚，移动过孔和关联走线还会重读核对网络。非零原生 DRC 用 555 三个临时副本验证，违规均为 13 条，3 → 1 mil 拒绝，3 → 4 mil 保留改善。间距要求为 5.9843 mil。学习仓 `docs/verify_drc_555.py` 可复现。过孔自动内移与逐字节回滚由合成测试覆盖，三副本实验只核验原生明细与比较逻辑。

**2026-12-18 语义复核**。恢复数字及电源域后缀，保留复合脚名。按解析后的网络和实际脚号去重，冲突整组转人工。多单元按 PART 隔离，原理图按器件和符号 UUID 补齐，命名冲突保持未知。555 离线三组告警数 2 / 3 / 1，Macropad 的 V33 阈值多检出 10 条线宽告警。多单元验证为合成样例，待真实多单元板。

**2026-12-18 写回复核**。按完整违规明细比较 DRC，按文档段、类型与 ID 限定豁免。遇非末尾 PCB 段拒绝写入。核对图层声明后用 POLY 补线，实测 555 临时副本 0.508 mm 缺口闭合，编辑器读回第 11 层路径 `[0,0,"L",20,0]`。故障注入验证按字节恢复。无图层表沿用 11，复杂板框仍需人工处理。

跨 AI 协作基础设施：`AGENTS.md`（唯一事实源）、`CLAUDE.md` / `GEMINI.md`（指向）、
`docs/STATUS.md`（状态快照）、`docs/项目日志.md`（账本）、`tools/log_entry.py`（条目生成器）。

远程与留痕：GitHub 公开仓 `YS-makera/zhuomo` 已建成并推送 `main`（14 条提交），`origin` 已建立 upstream 跟踪。

方向与口径：`AGENTS.md` §7 的「大模型不参与判定」已废止，改为「AI 负责语义与决策输入，Python 负责计算与落盘」。旧说法与报名立项原文相反，也与 `electrical.py` 的实际调用链相反（模型的 `power_rail_min_width_mm` 直接当判定阈值）。`README.md` 本来就与立项一致，无需改动。

三处立项欠账已还清：`fix --confirm-lcsc`（人工确认编号补填，端到端实测写回 `C25744`）、`check` 执行前 `lceda-pro` 环境预检（超时压到 4s、`--no-doctor` 可跳过、只写 stderr 不改退出码）、第二个 DRC 变差回滚用例（五项缺陷全量修复时恢复目标 PCB）。

根目录补 `LICENSE`（MIT，与 `pyproject.toml` 声明一致），GitHub 侧 License 不再为空。

可交付性兜底：`check` / `fix` 在「路径不存在」「找不到 `pcb/*.epcb2`」「解析到 0 个图元」三种情况下直接报错退出（退出码非 0），不再像以前那样对空目录输出「未发现问题」；`README.md` 新增「当前状态 Pre-alpha + 已知限制」与「3 分钟验证（不装 EDA、不配 Key）」两节，陌生人按文档三步就能看到真实报告。

解析器补真实覆铜：真实 EDA 的覆铜边框 `path` 是「源数组的数组」（`[[15,15,"L",...]]`），原来只处理扁平数组，导致真板覆铜一律读不到；`_parse_poly_path` 已支持嵌套并加回归测试。实测 555 例程板读回 `pours: 2`（GND 顶层/底层）。

Agent 接入路径打通：新增 `zhuomo skill install [--target <dir>]` 与 `zhuomo skill show`，一条命令把内置 `SKILL.md` 装进宿主 Agent 的 skills 目录（默认 `~/.claude/skills/zhuomo`）；本机已实测装到 `.claude/skills/zhuomo` 与 `.agents/skills/zhuomo` 并被宿主识别。`README.md` 新增「用 Agent 直接使用（推荐方式）」章节，含安装命令、自然语言示例与 Skill 的硬性行为约束。

**2026-12-18 三方只读审计后修复（8 处，全部带回归测试）**：① 语义白名单不再只认 `VCC/VDD` 全匹配，改为按分隔符拆词，补 `BAT/PVIN/VM/V+/V33/3V3/VOUT` 等真实脚名，纯数字脚名（`"5"`）视为「无脚名」走估算回退——修前真实工程 `AI-Macropad-v1` 的 `C1→U1`（脚名 `VCC/VDD`）被判「信号脚」而拒绝，修后正常采纳；② `power_rail_min_width_mm` 不再因网名不在白名单丢弃模型给的阈值（该板 `V33` 修复前丢 10 条宽度告警，修后恢复）；③ 重复标注改为去重（完全相同合并，多目标才拒绝），`target_pin` 兼容 `15.0`/`"015"`；④ 分页 `truncated` 只在还有后续数据时为真，文本模式补 `offset/next_offset`；⑤ 对照不再把同一条制造类告警既算「当前」又算「仅静态」；⑥ HTML 占位符先替换数据再插入板图，位号含 `@DATA@` 时不再把整份 payload 塞进每个标签（实测 2.4× 膨胀→1.0×），`severity` 未知时退回原值、`stats`/`review_items` 缺键不再崩；⑦ `fix --apply` **改为纯追加写**：保留原文件字节、换行符（CRLF 保留）与不含 `||` 的行，末行缺分隔符时先补 `|`；字节基线提前到快照加载前，检查（含联网查料）期间的外部改动会被拒绝而不是静默覆盖；回滚写入失败不再抛栈，改为写进 `fix_log.json` 并提示用备份还原；⑧ 过孔内移只跟随**同网**走线，异网走线贴近一律 `skipped`（修前会把 SIG_X 端点拖到 GND 过孔中心造成短路）；`_checked_drc` 拒绝 `passed=True + violationCount>0` 这类自相矛盾结果。测试 71 → **84**。

对外声明：`README.md` 顶部已加 Pre-alpha 警示（已经能用的 4 项 / 还不能用的 3 项），GitHub 仓库简介前缀加「【开发中 Pre-alpha】」，避免有人按现状安装后误判成成品。

**2026-12-18 复审 GPT 修复（2 提交）后追加 1 处修正**：`_violations()` 原先用完整明细（含 `position`、`globalIndex`、`clearance`、`description`）当违规身份，导致「过孔内移修好一条违规、它自己的其它违规位置随之漂移」被判成 *DRC 恶化 (1 → 1)，新增或变化 1 条明细* 并整库回滚——修好了却回滚。该版本改为**按对象身份比对**（`ruleName/errorType/layerIds/obj1/obj1Type/obj2/obj2Type`），位置、序号、描述、间隙视为同一违规的呈现细节；换对象/换规则/换层、数量增加照样回滚。测试 100 → **101**。

**阶段 2 真机联调（2026-12-15）**：用 EDA 4.1.78 真实创建并带内容（真实库器件 `RES-TH_BD3.0-L9.0-P13.0-D0.6`、4 条走线、过孔、焊盘、丝印文本）的 `.eprj3` 探针工程跑通全链路。修掉真实 `.epcb2` 的 5 类字段差异：`PAD` 用 `centerX/centerY + defaultPad{width,height,padType} + num`、`VIA` 用 `centerX/centerY + viaDiameter`、文本记录类型是 `STRING` 不是 `TEXT`、`LAYER_PHYS` 层号在记录 id 数组里、多 PCB 工程要跳过空模板 `PCB1`。`check` 在该真实板上识别 5 条告警（1 缺编号 + 4 悬空走线）；`fix --apply` 删掉 4 条悬空走线，`fix_log.json` 记录 DRC 前后均 `passed=true, violationCount=0`、未涉及区域零差异通过。

**2026-12-18 原生复检变更** 旧版本复用已打开会话。现要求保存并关闭目标工程，客户端保持连接。独立会话两次打开工程并等待指定画布，4.1.93+ 使用 checkDetailed。新增违规、结果不完整或目标重读不一致会中止或回滚。

**立创商城实时查料修复与真板验证（2026-12-16）**：原 `wmsc.lcsc.com/ftps/wm/product/search/global` 返回 404 信封的问题已切换修复：`LcscLookupClient` 主接口改为嘉立创 SMT 搜索 `POST https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList`，主接口未命中时按编号回退 `GET https://wmsc.lcsc.com/ftps/wm/product/detail?productCode=...`；补齐线程安全正/负/搜索缓存、MPN 词干回退、`RuleEngine.run()` 前 `prefetch_parts()` 并发预取与连续 3 次传输异常自动熔断断路器。真板实测：Probe 探针板联网 `check` 耗时 **1.62s**（原 10.0s）；555 呼吸灯板（21 器件）联网 `check` 检出缺货 7 项（`J2`/`LED1`/`LED2`/`Q1`/`U1`/`U2`/`J1`）与停产 6 项（`J2`/`LED1`/`LED2`/`U1`/`U2`/`J1`），正常库存电阻电容 0 误报，并为 `LED1`/`LED2`（→`C19171390`）、`Q1`（→`C2146` 等）、`U1`（→`C6986` 等）、`U2`（→`C725790` 等）给出真实同封装现货替代候选；缺失编号自动补填仅在器件带可检索 MPN/参数值且能匹配同封装现货时生效（如带 `Manufacturer Part=0402WGF1002TCE`、`Footprint=R0402` 的合成夹具 `zhuomo fix` dry-run 自动匹配出 `C25744`、`status=planned`）；像探针板 `R1` 这样无 MPN/阻值仅剩通用封装名时仍安全保持 `skipped`，交由 `--confirm-lcsc` 人工确认。

**零配置宿主 Agent 语义接入落地（提案 07 P0+P1+P2，2026-12-16）**：
- **P0 显式语义来源与降级可见性**：`CheckReport.to_dict()` 新增 `semantic_source`（`"ai" | "host-agent" | "static"`）、`semantic_degraded`、`semantic_degraded_reason`，Markdown 报告头同步展示语义来源与降级提示，不向 `findings` 注入 `skipped` 条目（保持干净板 0 误报）。
- **P1 与阶段 2.5**：宿主用 `summary --json` 读取完整器件和引脚，可用 `--max-components` 与 `--offset` 分页。直接 API 一次发送全量摘要。通过 `check --semantic <file | ->` 输入配对映射或含网络、脚号与理由的数组。校验供电证据，部分无效时保留有效项，整项失效回退。JSON、Markdown、HTML 同时列出静态与语义的独有项。555 实板回放拒绝定时 C3 和目标 R4，C5 到 U1.8 VDD 为 12.32 mm。未连接编辑器，未跑新 DRC。
- **P2 自定义 OpenAI 兼容端点**：`zhuomo check` / `nl-config` 新增 `--base-url` 与 `--model`，`OpenAICompatClient` 支持本地/免鉴权网关（如 Ollama `http://127.0.0.1:11434/v1`）且无 Key 时不发送空 `Authorization` 头。

接手方式：读本文件 + `docs/项目日志.md` 顶部 3 条，不要通读历史。

## 下一步（按优先级）

- 待 DSH 新会话实测单次启动、30 秒内打开主报告及朋友反馈。试用包与视频继续暂停。

- 等待用户和朋友亲自试用。演示视频暂不开始，试用包仍暂停。

- 受限丝印写入与撤销的实机验收已通过。后续由宿主新会话验证从自然语言点选到预览交付的耗时，可用其他密集排针板复测相邻标注。

- 阶段 6.6 实机验收。用用户指定原包在官方客户端另存后核对版本与 DRC，再由真实宿主记录从发起到看到报告的耗时。试用包按原要求暂停。

1. **阶段 5 工程复核**：由负责人实际导出一次决定并核对 48 → 25。两个宿主已同步，需新会话验证实际调用和交付耗时。补齐替代料推荐与自然语言配置的演示证据。阶段四六家实测封存在 `0ae1c3a` 和学习仓 21 号报告。新源码如需在线复测，另开批次。
2. **阶段 5 社区试用与演示视频**：在干净环境按 README 复现并开放试用收集反馈；录 5~8 分钟演示视频（终端可见，含阻塞跳过与 DRC 恶化逐字节回滚，带 `#嘉立创EDA AI生态热身赛`）。
3. **S1 可选优化（低优先）**：当前保留 `geometry_suspect` 铺铜全局保守跳过策略，仅在边界可信时再考虑按距离缩小阻断范围。

## 已知坑

- `python` 是 Windows 商店占位符，必须 `py -3.12`
- Windows 管道下 CLI 曾因 cp936 编码崩在读线程，已在 `cli.py` 强制 UTF-8
- 供应链规则里的现货/停产是动态数据，查不到时标「未确认」，不许硬判
- 立创商城旧搜索接口已失效（404），现已切至嘉立创 SMT 搜索 + LCSC 详情接口兜底；`tests/` 仍使用 `catalog_stub` / `search_stub` / monkeypatch 离线模拟，**测试全绿不代表外部接口永久不变**，线上接口字段变动仍需定期真机复测
- `cli_bridge.search_library_device()` 是死代码，从未被任何地方调用
- **`check` 默认联网查料（含并发预取与断路器）**：Probe 探针板实测 1.62s，555 板（21 器件 + 候选检索）约 29s；若连续 3 次网络错误会自动熔断降级。离线演示或批量对照仍建议加 `--offline-supply`（约 0.26~0.29s）
- 直连 `github.com:443` 可能间歇性失败（2026-12-14 实测：同一命令 16:00 成功、17:17 失败）。push 失败时改走本机代理重试即可；代理端口属本机环境，不写死进 `.git/config`，也不在此留档
- 原生检查前需等待 getReadyState、工程树内目标 UUID 和 waitForDocumentReady。不能只依赖 open 返回或固定延时。
- **真实 `.epcb2` 字段名与合成数据不同**：`centerX/centerY`、`defaultPad`、`num`、`viaDiameter`、文本记录类型是 `STRING`、`LAYER_PHYS` 层号在 id 数组里、多 PCB 时先选体积最大的（跳过空模板 `PCB1`）。写新解析代码时要同时覆盖两种形态
- **新建 session 里 PCB 图页会卡在 `notLoaded`**：`openDocument` 返回 `undefined` 也不报错。必须先等 `getReadyState()=='ready'` 且 `getAllPcbsInfo()` 非空再开；还不行就 `lceda-pro stop` + 杀掉全部 `lceda-pro` 进程后重开（残留渲染进程会抢画布）
- **删/建连线后立刻导网表会读到全空**：要先 `save()` → 关文档 → 重开 → 再导（`sch_ManufactureData.getNetlistFile`）
- **EDA 会在工程目录生成库缓存文件**（32 位十六进制文件名，约 400 KB）：属运行产物，已在 `.gitignore` 忽略，别误提交
- **原生 DRC 明细的单位是厂商原始单位**（4.1.128 上 1 单位 = 10 mil，`minDistance 0.4921` 即 4.92 mil），报错文案已标注「EDA 原始单位」；写文档或拼日志时不要当毫米用
- **同身份违规无法逐个追踪物理点**：DRC 明细若有多条同规则同对象记录且没有独立标识，比较器只能按不足量从大到小配对，理论上存在「修掉最差的一条、剩下的其实变差」被漏判的窗口（`08` 文档已声明该限制）

## 禁止触碰

`config/rules.default.yaml` 的规则 ID、`.zhuomo_backups/`、`fix_log.json`、`.env`
