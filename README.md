# TargetGate — 创新药靶点立项与反自欺决策沙盘 Skill

**TargetGate** 是一套面向创新药早研/临床策略/BD 团队的 **Cursor Agent Skill 与确定性门禁工具链**。它把「全链条开发排雷（From Target to Market）」、「Biotech 天选适应症五维标尺」与「未满足临床需求 T0→T+5 时空动态沙盘」固化为防漏检、防自欺的五阶段流水线，每次评估同时交付：

1. **冷酷客观的溯源立项说明文**（`runs/<slug>/report.md`，支持 `GO` / `CONDITIONAL_GO` / `NO_GO 建议枪毙`，绝不写“先定立项再凑论据”的背书论证文）；
2. **单文件离线全交互立项决策沙盘**（`runs/<slug>/<slug>_canvas.html`，零服务端、零外部 CDN，双击打开即可投屏交互切换时间轴、四方尺子、三级证据滤镜与原文溯源抽屉）。

---

## 项目文件树

```text
/home/huawei/wshare/TargetGate/
├── README.md                                        # 项目说明、文件树与快速启动指南
├── .gitignore
├── .cursor/
│   └── skills/
│       └── target-gate/                             # 全局软链至 ~/.cursor/skills/target-gate
│           ├── SKILL.md                             # 五阶段立项执行契约与三种入口路由
│           └── reference/
│               ├── 立项筛网与天选适应症标尺.md        # 技术5维+商业2维漏斗、天选适应症1-5分标尺
│               ├── 动态患者流与四维需求沙盘.md        # T0→T+5 前线截流推演、四把尺子、禁裸比规则
│               ├── 门控审查清单.md                   # 独立子Agent红队审查标准（G1-G9 + L1-L5）
│               └── 画布数据契约.md                   # findings.md 与 canvas_data.json 字段契约
├── scripts/
│   ├── target_api.py                                # 零依赖科学底座：OT v4 + NCIt全代号词典 + ChEMBL + 一键seed穷举 + 本地NCCN
│   └── render_canvas.py                             # 零依赖反自欺硬门禁校验器 + 单文件HTML沙盘打包器
├── templates/
│   └── canvas.html                                  # 深浅双主题全交互立项沙盘前端模板
├── tests/
│   ├── test_target_api.py                           # 全代号展开、死因归类与本地SoC读取单测
│   └── test_render_canvas.py                        # 九宫格覆盖与反自欺五项硬校验拦截单测
└── runs/
    └── demo_calr_mf/                                # 突变 CALR × 骨髓纤维化完整示例产物
        ├── findings.md
        ├── canvas_data.json
        ├── report.md
        └── demo_calr_mf_canvas.html
```

---

## 主要功能列表

1. **全分子研发代号词典 + 一键底盘穷举（堵死漏检黑洞）**
   - 临床登记库大量只填研发代号（如 `INCA033989`、`JNJ-88549968`）不写靶点名，且单一靶点库对新靶点严重滞后。`scripts/target_api.py` 自动合并 **Open Targets v4 + NIH NCI Thesaurus 词表子树 + ChEMBL** 构建全量代号词典，并一键并发扫穿 `ClinicalTrials.gov`（含 `TERMINATED/WITHDRAWN` 失败坟场 `whyStopped` 及同适应症**跨机制全部 II/III 期对手**）、`Europe PMC` 综述/指南与 `openFDA` CRL。
2. **跨仓库零重复造轮子协同**
   - 深水区检索直接复用 `/home/huawei/wshare/DogNose` 的 `pharma.py cn --only cde`（中国 CDE 临床登记）、`search.py` 与 `fetch.py --raw`（抓取港股 18A 招股书/美股 10-K 竞争章节、ByDrug 医药公众号管线盘点表、Google Patents 同族表做**集合差集对账**）；
   - 失败项目归因复用 `/home/huawei/wshare/ClinicalTrialCemetery` 死因标签体系；
   - 肿瘤标准治疗速查直接联动 `/home/huawei/wshare/guideline/deliverables_best/*_best.json` 结构化一手 NCCN 推荐。
3. **双保险反自欺硬门禁（Red Team 子 Agent + Python 代码强拦截）**
   - **第一道（`gate.md`）**：独立只读审查子 Agent 抽验原始链接，逐项核查医药红线 `G1–G9` 与立项反自欺红线 `L1–L5`；
   - **第二道（`render_canvas.py`）**：确定性代码强制校验九宫格信源全覆盖、不少于 2 条可证伪 `Kill Criteria`、`T0 → T+Launch` 动态患者流节点、四方利益尺子齐全、三级证据分立（`approved_fact / clinical_trial / hypothesis`）以及**非头对头跨试验对比强制锁死不可比警示**。缺任意一项直接报错拒绝生成画布。
4. **单文件离线交互式立项决策沙盘（`*_canvas.html`）**
   - 支持 `T0 现状 ⇄ 预计上市年推演 ⇄ 同屏对比`、四方利益相关者视角切换、三级证据高亮滤镜、竞品实时检索、失败坟场卡片以及点击任意 `[F#]` 即刻定位原文摘录与直达 URL 的右侧抽屉。

---

## 快速启动 / 运行指南

本仓库脚本仅使用 **Python 3.12 标准库**，无需安装任何第三方依赖。

### 1. 在 Cursor 中直接触发 Skill

全局软链已配置于 `~/.cursor/skills/target-gate`，在任意工作区直接用自然语言提问即可触发：
- **模式 A（给靶点筛天选适应症）**：「用 TargetGate 帮我评估一下突变 CALR 或 MDM2 靶点立项，筛出最适合 Biotech 切入的首发适应症」
- **模式 B（靶点 × 适应症深评与枪毙裁决）**：「评估靶向 mutCALR 做骨髓纤维化立项，推演 5 年后患者流洗牌并给出 Go/No-Go 和一票否决标准」
- **模式 C（给适应症反推差异化靶点）**：「骨髓纤维化或小细胞肺癌二线在 5 年后还有什么非内卷的差异化靶点立项机会？」

### 2. 命令行直接调用工具链

```bash
cd /home/huawei/wshare/TargetGate

# 1) 查询靶点生物学、多模态成药性与在靶安全性
python3 scripts/target_api.py profile CALR

# 2) 构建三源并集【靶点 -> 全量研发代号/通用名词典】
python3 scripts/target_api.py molecules MDM2

# 3) 一键执行底盘穷举（自动建代号词典 + 扫穿全球临床/坟场/跨机制II-III期对手/综述/CRL）
python3 scripts/target_api.py seed --target CALR --indication "myelofibrosis" --out runs/my_run/seed_bundle.json

# 4) 速查本地结构化 NCCN 指南各线标准治疗（SoC）
python3 scripts/target_api.py soc kidney

# 5) 执行九宫格与反自欺硬门禁校验，渲染单文件离线交互沙盘 HTML
python3 scripts/render_canvas.py \
  --data runs/demo_calr_mf/canvas_data.json \
  --findings runs/demo_calr_mf/findings.md \
  --out runs/demo_calr_mf/demo_calr_mf_canvas.html

# 6) 运行全量单元测试
python3 -m unittest discover -s tests -p 'test_*.py' -v
```
