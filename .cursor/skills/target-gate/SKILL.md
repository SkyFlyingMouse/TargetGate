---
name: target-gate
description: >-
  Evaluate innovative drug target initiation (立项评估), match targets with Biotech-optimal
  indications (天选适应症筛选), model dynamic T0-to-launch patient flows and multi-stakeholder
  unmet medical needs (未满足临床需求时空推演), and render both source-grounded markdown reports
  and offline single-file interactive HTML decision canvases (*_canvas.html). Use whenever
  the user asks to evaluate a drug target or target-indication pair for project initiation,
  screen indications for a target, discover differentiated targets for a disease, analyze
  unmet clinical needs, or make Go / Conditional-Go / No-Go portfolio decisions.
---

# TargetGate：创新药靶点立项与反自欺决策沙盘

## 核心铁律（立项第一原则）

1. **绝不写“论证文”，只做冷冰冰的“说明文”**：禁止预设“这个靶点必须立项”去搜刮利好碎片。必须把致命短板、前人失败死因、5 年后前线截流风险与一票否决红线（Kill Criteria）摊在桌面上——哪怕最终裁决是 `NO_GO（建议枪毙）`。
2. **禁止裸搜靶点名就收工**：临床试验常只填研发代号（如 `INCA033989`、`KRT-232`）不写靶点名；新靶点在单一数据库中严重滞后。必须先用 `target_api.py` 展开**全分子代号词典**并跑完一键底盘穷举，再做招股书/10-K/ByDrug 集合差集对账。
3. **证据三级分立、跨试验锁死横比**：所有事实必须落入 `findings.md`，严格区分 `approved_fact`（已获批/法定披露实锤）、`clinical_trial`（临床试验期数据）、`hypothesis`（临床前/机制推演）；非头对头数据强制锁死不可比警示。

---

## 工具箱（本仓底座 + 复用 DogNose 铲刀）

定位仓库根目录：`TARGETGATE_DIR=/home/huawei/wshare/TargetGate`，`DOGNOSE_DIR=/home/huawei/wshare/DogNose`。

### 1. 本仓一键防偷懒科学底座与画布门禁（纯标准库，可并发）
```bash
# 一键底盘穷举：自动建【OpenTargets + NIH NCI词表 + ChEMBL】全分子代号词典，
# 并扫穿 CT.gov 全球管线、失败坟场(whyStopped)、同适应症跨机制 II/III 期对手、综述/指南与 FDA CRL
python3 "$TARGETGATE_DIR/scripts/target_api.py" seed \
  --target "CALR" \
  --indication "myelofibrosis" \
  --out "$TARGETGATE_DIR/runs/<slug>/seed_bundle.json"

# 单项按需查询（靶点成药性与在靶毒性 / 候选适应症遗传学得分 / 本地结构化 NCCN 指南）
python3 "$TARGETGATE_DIR/scripts/target_api.py" profile "MDM2"
python3 "$TARGETGATE_DIR/scripts/target_api.py" indications "CALR" --limit 20
python3 "$TARGETGATE_DIR/scripts/target_api.py" soc "kidney"

# 反自欺硬门禁校验 + 生成单文件离线交互式立项沙盘 HTML（少查一格信源或缺引用直接报错拦截）
python3 "$TARGETGATE_DIR/scripts/render_canvas.py" \
  --data "$TARGETGATE_DIR/runs/<slug>/canvas_data.json" \
  --findings "$TARGETGATE_DIR/runs/<slug>/findings.md" \
  --out "$TARGETGATE_DIR/runs/<slug>/<slug>_canvas.html"
```

### 2. 复用 DogNose 深水区检索与抗反爬抓取
```bash
# 中国 CDE 登记平台（必查！抓国内独家 CTR 管线与登记在合作方名下的联合试验）
uv run --project "$DOGNOSE_DIR" python "$DOGNOSE_DIR/scripts/pharma.py" cn "中文药名或靶点" --only cde

# 9 源融合搜索（找港股 18A 招股书竞争章节、SEC 10-K、ASCO Post、核心专利号）
uv run --project "$DOGNOSE_DIR" python "$DOGNOSE_DIR/scripts/search.py" "关键词" --limit 10

# 正文与表格抓取（抓 ByDrug 医药公众号盘点表、Google Patents 同族表务必加 --raw 保表格！）
uv run --project "$DOGNOSE_DIR" python "$DOGNOSE_DIR/scripts/fetch.py" "URL" --raw --max-text 12000
```
**重要约束**：`DogNose` 的 `search.py`、带浏览器的 `fetch.py` 与 `pharma.py cn` 共用全局单例 9223 端口 Chromium，**严禁多进程并行调用浏览器命令**（必须串行执行；纯 HTTP 命令如 `target_api.py`、`pharma.py trials/lit/fda` 可自由并行）。信源开法与死路黑名单见 `/home/huawei/wshare/DogNose/.cursor/skills/dognose/reference/医药信源手册.md`，终点与统计判读见 `/home/huawei/wshare/DogNose/.cursor/skills/dognose/reference/临床数据判读.md`。

---

## 五阶段标准执行流水线

产物统一落盘在 `/home/huawei/wshare/TargetGate/runs/<slug>/`（除非用户仅问一句常识性轻问题）。

```
阶段1 探针与边界锁定 → 阶段2 plan.md + seed底盘穷举 → 阶段3 补盲对账写 findings.md
                                    ↑                                  ↓
                                    └────── 阶段4 独立子Agent门控 gate.md（最多2轮）
                                                       ↓ 通过
                                    阶段5 render_canvas硬校验 + 双交付(report.md + *_canvas.html)
```

### 阶段 1：入口判别与单次边界锁定

先跑 `target_api.py profile <target>`（或适应症探针）摸清基本盘，判别属于哪一种立项入口：

- **模式 A（给定靶点筛切口，如“突变 CALR 值不值得立项”）** → 重点跑成药性/在靶毒性 + 用「天选适应症五维标尺」横向比选首发适应症与谱系拓展路线。详见 [立项筛网与天选适应症标尺.md](reference/立项筛网与天选适应症标尺.md)。
- **模式 B（给定靶点 × 适应症深评，如“MDM2 抑制剂做骨髓纤维化二线”）** → 重点跑全链条排雷 + `T0 → T+5` 动态患者流截流沙盘 + 四把尺子冲突 + 明确 `GO / CONDITIONAL_GO / NO_GO` 裁决。详见 [动态患者流与四维需求沙盘.md](reference/动态患者流与四维需求沙盘.md)。
- **模式 C（给定适应症反推差异化靶点，如“MF 或 SCLC 还有什么新靶点机会”）** → 先拆现行 SoC 硬缺口与 T+5 年前线洗牌后的残余人群，再汇总多机制候选靶点漏斗筛出非内卷切口。

随后用 `AskQuestion` **一次性问清边界**（只问一次，未答项按默认假设写入 `plan.md`）：
1. **目标分子模态与自身平台假设**（小分子 / 单抗 / 双抗 / ADC / PROTAC / 不限，默认：不限模态、按最优临床差异化评估）；
2. **目标市场与研发周期锚点**（默认：中国 + 美国市场，预计上市推演年份 `T+5` 即当前年份 +5 年）；
3. **首发适应症范围**（模式 A 是否限定疾病大类，模式 B 锁定具体线数/人群）。

### 阶段 2：生成 `plan.md` 并执行 `seed` 一键底盘穷举

1. 在 `runs/<slug>/plan.md` 写入：边界与假设、立项子问题、**九宫格信源核查表**（初始状态全标 `未查`）、预设枪毙红线关注点。
2. 立即运行 `target_api.py seed --target <symbol> [--indication <disease>] --out runs/<slug>/seed_bundle.json`，一次性拿齐靶点安全性、全分子代号词典、CT.gov 全球临床与失败坟场、同适应症跨机制 II/III 期管线、综述/指南与 FDA CRL。

### 阶段 3：深水区补盲、集合差集对账与落盘 `findings.md`

对照 `seed_bundle.json`，用浏览器/搜索工具补齐 API 覆盖不到的 30% 深水区，并严格执行**交叉对账**：

- [ ] **中国 CDE 补盲**：对靶点中文名及核心分子中文名运行 `pharma.py cn --only cde` + 检索 CDE 受理号/突破性治疗公示，抓国内独家管线与联合用药试验。
- [ ] **招股书 / 10-K / ByDrug 差集对账（防漏检核心）**：至少抓取 1 份同赛道港股 18A 招股书「竞争格局」章节或美股竞品 `10-K Competition` 章节，并用 `curl` + `fetch.py --raw` 查 `ByDrug` 近一年医药公众号管线盘点表。将外部表格出现的研发代号与 `seed_bundle.json` 做差集比对——**凡漏网代号必须逐个反查补入，直到连续两轮零新分子代号**。
- [ ] **商业真实验证与 BD 信号**：查现行标杆药公司年报真实净销售额（证明市场无需从零教育）、医保/挂网定价、近 3 年同赛道 BD 交易总额与**首付款比例**（SEC 8-K Exhibit / 港交所公告）。
- [ ] **近 12 个月会议数据与核心专利同族**：查 `ASCO Post` / 公司 IR 补未发正刊的最新临床读出；用 `fetch.py <Google Patents URL> --raw` 抽核心专利同族表与到期窗口。
- [ ] **规范写入 `findings.md`**：所有要进报告和画布的事实，统一按 [画布数据契约.md](reference/画布数据契约.md) 规定的 `### [F1] 标题` 键值块写入 `runs/<slug>/findings.md`（含 `tier`、`level`、`strength`、`url`、`quote`）。每查完一格同步更新 `plan.md`。

### 阶段 4：独立子 Agent 门控（`gate.md`）

**严禁自己给自己判卷。** 用 `Task` 工具起一个只读 `generalPurpose` 子 Agent，喂给它 `runs/<slug>/plan.md`、`runs/<slug>/findings.md` 及 [门控审查清单.md](reference/门控审查清单.md)：
- 子 Agent 不做新搜集，只负责抽验 3-5 个关键数字回原始 URL 核对，并逐条审查医药通用红线 `G1-G9` 与立项专属红线 `L1-L5`，输出 `runs/<slug>/gate.md`。
- 不通过则回阶段 3 补挖并重审（最多回环 2 轮；仍未解决的客观盲区如实写入 `DeadEnd`）。

### 阶段 5：代码门禁强校验与双产物交付

本阶段**禁止捏造 `findings.md` 以外的新事实**：
1. 按 [画布数据契约.md](reference/画布数据契约.md) 生成 `runs/<slug>/canvas_data.json`。
2. 运行 `python3 scripts/render_canvas.py --data ... --findings ... --out runs/<slug>/<slug>_canvas.html`。若报 `CanvasValidationError`，逐项修复缺失引用、漏标非头对头警示或空缺槽位，直至校验通过。
3. 撰写 `runs/<slug>/report.md`（冷冰冰的客观立项说明文，正文标 `[F#]`，文末附完整 URL 来源表），与 `<slug>_canvas.html` 一并交付用户。

---

## 参考文档索引（一级直达）

- 立项双维漏斗、CMC/注册排雷与天选适应症五维标尺：[reference/立项筛网与天选适应症标尺.md](reference/立项筛网与天选适应症标尺.md)
- T0 vs T+5 动态患者流洗牌模型与四把尺子拆解：[reference/动态患者流与四维需求沙盘.md](reference/动态患者流与四维需求沙盘.md)
- 独立审查子 Agent 门控标准（G1-G9 + L1-L5）：[reference/门控审查清单.md](reference/门控审查清单.md)
- `findings.md` 与 `canvas_data.json` 结构规范：[reference/画布数据契约.md](reference/画布数据契约.md)
