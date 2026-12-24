# Verifier v2 ATE 分 bin 规则（`latexpdfrebuild.binning/1`）

本设计借用半导体 ATE 分 bin 的核心结构，而不是简单的“A/B/C 打分”：

* **硬 bin（H1–H5）**：决定**怎么处置**（交付、条件交付、修复重测、不良、无效/中止）。
* **软 bin（Bxx）**：给出**主原因码**（稳定编号、优先级、可否重测、建议动作）；次要软 bin 全部保留在 `secondary_bins`。
* **优先级仲裁**：一个样本只取一个主软 bin 计入良率和帕累托；所有命中的软 bin 都列在 `all_bins`。
* **not_run 与 fail 分离**：前置检查或编译失败导致后续项未测时，这些维度标 `not_run`，绝不当作通过，也不伪造失败原因。
* **abort bin 独立**：输入越界（B90/B91）或验证器自身异常（B99）进 H5，不计入转换器不良率。
* **FPY / Final Yield**：支持确定性修复后重测，同时报告一次通过率（FPY）与最终良率。

---

## 1. 硬 bin（H1–H5）

| 硬 bin | 名称 | disposition | 含义 |
|---|---|---|---|
| `H1` | 良品交付 | `pass` | 全部适用门禁通过且无失败软 bin（`summary.passed` 同时要求 `hard_gates_passed=true` 与 `hard_bin=H1`），可直接交付；CLI 退出码 0 |
| `H2` | 条件/降级交付 | `conditional` | 内容/公式/样式未硬坏，但存在版面风格漂移、允许范围内的微差或用户跳过检查 |
| `H3` | 可修复后重测 | `retest` | 内容和公式未判硬错，但 `.md` 有 KaTeX 风险、`.tex` 语法不平衡或布局盒子堆砌（AI profile） |
| `H4` | 硬不良 | `reject` | 正文字符错/漏、阅读顺序错、公式 AST 不一致、图片/矢量/规则丢失、编译失败等 |
| `H5` | 无效/中止 | `abort` | 原始输入超出范围/损坏/加密（B90/B91），或验证器自身异常（B99）；不计为转换器失败 |

---

## 2. 软 bin 表与优先级

`priority` 数值越小优先级越高；一个结果取最小 `priority` 的非通过 bin 作为主 bin（若无失败才取 `B10`/`B11`）。
下表“默认可重测”表示支持进入重测策略；当前内置自动修复实现仅覆盖 `B30`（Markdown KaTeX 风险规范化），其他标记 `retestable=true` 的 bin 表示**适合重测但目前需外部修复动作**。

**安全不变量**：`bin_hard_overrides` 可以把失败软 bin 在 `H2/H3/H4/H5` 之间调整，但**禁止把默认非 H1 的失败软 bin 覆盖为 H1**；此类覆盖会被忽略（保持默认硬 bin），并记录在 `binning.override_warnings`。即使所有维度未命中软 bin，只要 `summary.hard_gates_passed=false` 也强制落入 `B89/H4`，不会给出 `H1`。

| 软 bin | name | 优先级 | 默认硬 bin | 默认可重测 | 触发条件摘要 |
|---|---|---:|---|---|---|
| `B99` | VERIFIER_ABORT | 0 | H5 | 是（修验证器） | 验证器内部异常、PDF 抽取异常 |
| `B90` | INPUT_OUT_OF_SCOPE | 2 | H5 | 否 | 原始 PDF 不存在或（开启 `--require-tex-source` 时）非 TeX 生成 |
| `B91` | INPUT_CORRUPT | 3 | H5 | 否 | 原始 PDF 加密、无页或打不开 |
| `B43` | FORMULA_SCRIPT | 10 | H4 | 是 | 公式脚本空间归属门禁失败（**仅 `facsimile` profile 默认开启硬门禁**） |
| `B44` | FORMULA_STRUCTURE | 11 | H4 | 是 | 提供 `--ref-tex` 时公式 AST 数量或精确数不一致，且 **PDF 本身未匹配**（PDF 已匹配时改记 `source_style_diff` 警告，不触发 B44） |
| `B45` | OBJECT_LOSS | 15 | H4 | 是 | 图片逐对象丢失/内容被替换、曲线/填充矢量、直线、rule 或链接/注解丢失（近零丢失，无 25% 容差） |
| `B40` | TEXT_SUBST_OR_GARBLE | 20 | H4 | 否 | 正文字符替换（非纯顺序问题） |
| `B41` | TEXT_MISSING_EXTRA | 21 | H4 | 否 | 正文漏字/多字（非多重集合相同） |
| `B42` | READING_ORDER | 22 | H4 | 否 | 多重集合相同但阅读顺序不同（优先判定，即使对齐被分解为删除+插入） |
| `B48` | OUTPUT_PDF_UNREADABLE | 28 | H4 | 是 | 重建 PDF 缺失、损坏、加密（非编译失败路径） |
| `B46` | TEX_COMPILE_FAIL | 30 | H4 | 是 | 触发编译但非零退出、超时或未产出 PDF（此时后续 PDF 比对标 `not_run`） |
| `B47` | STYLE_LOSS | 35 | H4 | 是 | 粗体/斜体/字族类/小型大写或字号档差异超出样式规则（即使内容同时失败也保留为次级 bin） |
| `B31` | TEX_SYNTAX_BALANCE | 40 | H3 | 是 | `.tex` 花括号、环境、数学定界符或 `\left`/`\right` 不平衡 |
| `B30` | MD_KATEX_RISK | 41 | H3 | **是（内置自动修复）** | `.md` 数学段含 `\mskip`/`\mkern`/裸 `\xymatrix` 等风险命令 |
| `B33` | MD_SYNTAX_BALANCE | 42 | H3 | 否 | `.md` 数学定界符/花括号/环境不平衡（且无 KaTeX 风险） |
| `B32` | TEX_FORMULA_AST_PARSE | 43 | H3 | 否 | 小 AST 解析器无法解析某些 `.tex` 数学段（**默认关闭硬门禁**，可配 `formula_ast_parse_gate=true`） |
| `B22` | LAYOUT_CLONE_BLOAT | 50 | H3（AI）/ 不触发（visual/facsimile） | 是 | `.tex` 布局盒子命令密度超过 profile 阈值（`ai_read` 默认 120/1000 token） |
| `B20` | LAYOUT_STYLE_DRIFT | 60 | H2（facsimile 为 H4） | 是 | 忽略换行分页后，行距/边距/字号层级/字族分布整体漂移超容差 |
| `B21` | STYLE_MINOR_TOLERANCE | 61 | H2 | 否 | 仅字号档微差且比例低于 `minor_style_max_ratio` 且 profile 允许降级 |
| `B23` | CHECKS_SKIPPED_NOT_RUN | 62 | H2 | 是 | 未发现已测失败，但有用户跳过项（如 `--no-objects`）导致的 `not_run` |
| `B89` | GATE_OTHER_FAIL | 80 | H4 | 是 | 兜底：硬门禁未过但未命中细分项（报告中给出未过维度） |
| `B10` | PASS_PRIME | 100 | H1 | 否 | 全部硬门禁过且无 H2/H3 命中，且综合分 ≥ `prime_score_min` |
| `B11` | PASS_STANDARD | 101 | H1 | 否 | 全部硬门禁过且无 H2/H3 命中（综合分未达 prime 线） |

### 脚本空间门禁为什么默认不完全开启？

PDF 层面只看“脚本字号的基线相对偏移”在**允许换行/行距重排**时存在不稳定参考线问题。为此：

* `spatial` 指标在所有 profile 中都计算并报告，且影响 `formula` 连续分；
* 硬门禁开关 `spatial_script_hard_gate` 在 `ai_read` / `visual` 默认 **false**，在 `facsimile` 默认 **true**；
* 若关闭硬门禁但检测到异常，`summary.spatial_script_warning=true`，报告依然如实提示，不静默吞掉；
* 公式结构的硬门禁在提供 `--ref-tex`（原 LaTeX 源码配对评测）时使用 AST 精确比较（`B44`）。

---

## 3. Profile（分档规格）与可配置阈值

类比 ATE 按不同芯片规格档分 bin：同一份重建结果在不同产品 profile 下可进不同 bin。

| profile | 定位 | 布局盒子密度阈值 | 次级样式微差降级 | 脚本空间硬门禁 |
|---|---|---|---|---|
| `ai_read` | AI 读取（语义与 token 优先） | 120/1000 token（超出进 B22/H3） | 允许（≤0.5%，仅字号档） | 关（只告警） |
| `visual` | 人眼视觉近似 | 不限制 | 允许（≤1%，仅字号档） | 关（只告警） |
| `facsimile` | 逐页影印保真 | 不限制 | 不允许 | 开 |

### 自定义覆盖 JSON

```json
{
  "profile": "ai_read",
  "overrides": {
    "prime_score_min": 95.0,
    "layout_noise_max_per_1000_tokens": 80.0,
    "minor_style_max_ratio": 0.0,
    "weights": {"content": 0.45, "formula": 0.30, "style": 0.10, "objects": 0.10, "layout": 0.05},
    "bin_hard_overrides": {"B21": "H4"},
    "formula_ast_parse_gate": false
  }
}
```

CLI 传 `--binning-config overrides.json`。`--profile` 显式给出时覆盖 JSON 中的 `profile` 字段；`overrides` 做深合并。

---

## 4. 良率、FPY 与帕累托定义

批量报告 `batch.summary`（schema `latexpdfrebuild.batch/1`）：

* `first_pass_yield`（FPY）：重测前硬 bin 为 H1 的比例；
* `final_yield`：重测后硬 bin 为 H1 的比例；
* `hard_bins_first_pass` / `hard_bins_final`：首次/最终硬 bin 计数；
* `soft_bins_primary`：主软 bin 分布（用于稳定统计）；
* `failure_pareto`：非 H1、非 H5 的主失败软 bin 按数量降序排列，含 `count`、`share`、`cumulative_share`；
* `invalid_or_abort`：H5 数量单独统计，**不混进转换器失败帕累托**；
* `mean_composite_score`：平均分（仅供参考，不替代良率门禁）。

批量 CLI 默认要求 `final_yield >= --min-yield`（默认 `1.0`）才退出 0；例如 `--min-yield 0.95` 允许 95% 交付门槛。

---

## 5. 验证器自校准（黄金基线 + 变异样本）

```powershell
python -m latexpdfrebuild verify-selftest
```

`selftest.py` 用 PyMuPDF 构造带 TeX producer 元数据的合成 PDF，包含 1 个黄金基线和 5 个受控变异：

1. 漏字 → 期望 `H4/B41`；
2. 换字 → 期望 `H4/B40`；
3. 粗体丢失 → 期望 `H4/B47`；
4. 上标变下标（开启 `spatial_script_hard_gate`）→ 期望 `H4/B43`；
5. 丢图片 → 期望 `H4/B45`。

基线必须判 H1，且全部变异命中预期软 bin，`mutation_detection_rate` 才为 1.0。修改验证器后建议先运行 `verify-selftest`。
