# 琢磨 Zhuomo 架构设计

## 1. 设计原则：AI 管理解与选型，Python 管几何与落盘

在 PCB 投板前审查和局部修改中，大模型与确定性程序各自有明确的边界：

- **纯静态规则引擎的短板**：面对不同作者画的陌生 `.eprj3` 工程，网络命名与电容标注高度多样，仅靠正则表达式容易产生大量误报（例如把晶振负载电容或信号耦合电容当成去耦电容，把给 LED 供电的 `3V3` 当成大电流电源轨）。
- **纯大模型改图的风险**：PCB 坐标精度在毫米/mil 级，直接让模型生成或修改坐标极易引发短路、断网或误删走线。

因此 **琢磨 Zhuomo** 采用两层协作架构：

```text
.eprj3 工程目录
   │
   ├──► [eprj3_parser.py] ──► BoardSnapshot (毫米坐标、焊盘、过孔、丝印、走线、板框、敷铜、BOM)
   │         │
   │         ├──► [ai/semantic.py] ──► 仅输入精简电路摘要 ──► SemanticContext (关键信号 / 去耦对 / 电源线宽建议)
   │         │                                                        │
   │         ▼                                                        ▼
   │    [rules/*] ◄─────── 合并 YAML 规则配置 + 语义上下文 ◄───────────┘
   │         │
   │         ├──► [ai/alternatives.py] ──► 缺货/停产/缺料号时的同封装候选排序与对比
   │         │
   │         ▼
   │    CheckReport (12 条规则, ERROR / WARNING / INFO)
   │
   └──► [fixer/engine.py] (默认 dry-run diff；显式 --apply 才落盘)
             ├── 1. 创建带时间戳的原工程备份 (.zhuomo_backups/)
             ├── 2. 仅执行 5 类可控局部修复，遇到需重布线即跳过并给出人工定位指引
             ├── 3. verify_untouched_records() 校验未涉及图元零差异
             ├── 4. [cli_bridge.py] 调用 lceda-pro 复跑 DRC
             └── 5. DRC 变差或零差异校验失败 -> 自动回滚到备份并记录原因；否则写入 fix_log.json
```

## 2. `.eprj3` 格式与单位约定

- `.epcb2` / `.esch2` 采用以 `DOCHEAD` 分段的日志文档格式，每条记录为：
  `{"type":"<TYPE>","ticket":<int>,"id":"<id>"}||{<JSON载荷>}|\n`
- 写入时严格使用 `LF (\n)` 换行符与行尾 `|`。
- 同一文档内相同 `(type, id)` 按 `ticket` 最大值生效，载荷为 `""` 表示墓碑删除。
- PCB 文档单位为 `mil`（`1 mm = 1000 / 25.4 mil ≈ 39.37007874 mil`），解析层统一转换为 `mm` 供几何规则计算，写回时再转换回 `mil` 并递增 `ticket`。

## 3. 多模型兼容层

`src/zhuomo/ai/providers.py` 基于标准库 `urllib.request` 实现 OpenAI 兼容 `/chat/completions` 接口调用，内置 6 家厂商默认端点配置：

- `deepseek` (`DEEPSEEK_API_KEY`)
- `google` (`GEMINI_API_KEY`)
- `qwen` (`DASHSCOPE_API_KEY`)
- `zhipu` (`ZHIPU_API_KEY`)
- `moonshot` (`MOONSHOT_API_KEY`)
- `minimax` (`MINIMAX_API_KEY`)
