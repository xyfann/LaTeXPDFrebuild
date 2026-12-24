# 测试体系与 Verifier v2 高复杂度测试集

本文说明 LaTeXPDFrebuild 的分层测试方法，重点介绍从现代软件工程角度为验证器 v2 扩增的**高复杂度基准测试集**（`verify-corpus`）。

> **定位声明**：验证器 v2 与 `verify-corpus` 是独立于 `convert` 的测试与验收设施；**转换器代码（`analyze.py` / `emit.py` 等）保持挂起不动**。
> 所有测试模板均为本项目自造、可公开再分发的 LaTeX 片段，**不包含任何私有测试集内容**。

## 1. 为什么不能只靠“几个 PDF 编译后比一比”

传统的验证器测试通常只有少量固定样本（正样本应 PASS，手工改坏的负样本应 FAIL），容易隐藏三类问题：

1. **特化与过拟合**：测试集字体、宏包或结构单一，验证器只要碰巧适合这几份文档就全绿，换字体/换排版结构后误判。
2. **漏检（假 PASS，escape）比误杀更危险**：少一张图、把 `\mathcal` 换成普通体、把黑体加粗换成宋体，如果验证器还给 `H1` 良品的分，用户就会把错误结果直接喂给模型。
3. **测试代码自身腐化（anchor rot）**：字符串替换找不到目标锚点时静默返回原文，测试用例看似在跑，实际在“自己比自己”，产生虚假的 100% 通过。

因此我们从软件工程的**蜕变测试（Metamorphic Testing）**、**故障注入/变异测试（Mutation Testing）**、**基于性质的测试与模糊测试（Property-Based Testing & Fuzzing）**、**黄金基线与基线账本回归门禁（Golden Baseline & Regression Ledger）**四个角度扩增测试集。

## 2. 测试分层

| 层 | 内容 | 运行成本 | 失败语义 |
|---|---|---|---|
| L1 常规单元测试 | `tests/test_*.py`：token 样式、分 bin 仲裁、评分、HTML 报告、CLI 参数等 | 秒级 | 新代码逻辑错误 |
| L2 语料自测 | 模板 ID 唯一、每个变换非恒等且锚点存在、无私有字样、对抗测试确定性 | <0.5s | 测试集自身腐化 |
| L3 蜕变测试（不变量） | 11 条“内容/语义等价”的 TeX 变换（分页、`\(...\)`、宏展开、`\left/\right`、连字、字体替换等），期望仍判 H1 或内容与样式通过 | 需编译 | 验证器**误杀（False Reject）** |
| L4 故障注入（变异测试） | 20 个真实 TeX 源码变异（17 个 core + 3 个 subtle）：上下标拍平、符号翻转、粗斜体丢失、中文黑体丢失、部分丢图/换图、丢矢量路径、段落换序、大流单字修改等 | 需编译 | 漏检进 H1 = **假 PASS（Escape）**；`H5` = 验证器自身崩溃；软 bin 不匹配 = 归因错误 |
| L5 基线自一致性 | `self_identity`（原 PDF 比自己）、`independent_recompile`（同源独立编译两份互比）、`ref_tex_self_ast`（TeX 源码公式 AST 自比） | 需编译 | 度量本身的噪声/不确定性（oracle 不稳） |
| L6 属性模糊与对抗单元 | 固定 seed 的随机流/随机 LaTeX 数学表达式生成，测 Levenshtein 距离界、pass⟺序列相等、字体别名不变量、AST 解析与等价性质等 | 秒级 | 系统性算法缺陷（非个案） |
| L7 基线账本回归门禁 | `tests/verifier_corpus_baseline.json` 记录每个 case 当前是否达到预期；区分 **新回归** 与 **已知缺陷（XFAIL）/修复（XPASS）** | smoke 热缓存约 15–40s | 修复一处不能弄坏另一处 |

## 3. 自造模板覆盖面（16 份，3 种引擎）

位于 `src/latexpdfrebuild/verification/corpus_templates.py`：

- **引擎**：`pdflatex`、`xelatex`（中文 SimSun/SimHei/KaiTi 与 unicode-math）、`lualatex`（Unicode 数学与文本）。
- **字体体系**：Computer Modern + 大量自定义宏（`\R`、`\ceil` 等）、newpx（Palatino）、libertine、newtx、LM 数学字母族。
- **数学与结构**：`amsmath` 多行/矩阵/对齐网格、上下标与 `\mathcal`/`\mathbb`、定理环境/列表样式、`hyperref` 超链接与脚注。
- **非纯文本对象**：4 张不同颜色/尺寸 PNG + TikZ 多圆填充与曲线路径、表格横线/竖线、双栏排版。
- **高熵与大规模**：英文断词与连字散文、60 段以上密集多页文档（非 marginal token >16,000，超过 `stream.py` 的 8,000 autojunk 阈值）。

## 4. 运行方式

### 4.1 命令行 `verify-corpus`

```powershell
# 快速 smoke 子集（23 个编译案例 + 精简 fuzz），并与默认基线账本比对
python -m latexpdfrebuild verify-corpus --smoke `
  --baseline tests\verifier_corpus_baseline.json `
  --json-out out\verify_corpus_smoke.json `
  --html out\verify_corpus_smoke.html

# 完整 79 案例基准（默认即 full；首次需多引擎编译，之后命中 out/verifier_corpus_cache 缓存）
python -m latexpdfrebuild verify-corpus `
  --baseline tests\verifier_corpus_baseline.json `
  --json-out out\verifier_corpus_full.json `
  --html out\verifier_corpus_report.html `
  --md out\verifier_corpus_report.md
```

退出码规则：
- 传了 `--baseline`：仅当 `regression_count == 0` 且 `harness_issues` 为空时返回 `0`。
- 不传 `--baseline`：只要测试夹具本身编译/锚点正常（`harness_issues` 为空）就返回 `0`——**基准里发现的验证器漏检/误杀属于“发现”，不会把测试运行器本身判为失败**。

### 4.2 单元测试与 CI 门禁

```powershell
py -3.14 -m unittest tests.test_verifier_corpus -v
py -3.14 -m unittest discover -s tests
```

另有 `tests/test_verifier_v2_p0.py` 专门覆盖 P0 回归：丢 1/4 图、同尺寸换图、重缩放容忍、矢量丢失容忍拆分的边界、链接丢失、大低熵流单/双修改精确定位、两遍编译与 `-no-shell-escape`、失败重编不复用旧 PDF。

以及 `tests/test_verifier_v2_plan_a.py`（16 项，覆盖第二轮复查实证的安全盲区）：默认 profile 同行上下标翻转、孤立 `x`/`Civil`/`2024` 丢行不误滤、显式缺失 `tex/md/ref_tex` 路径与批量 `--md-dir` 缺文件不冒 H1、去空格 `hello world`→`helloworld` 与 `²` 折叠、图片换位、超链接改址、提取异常 fail-closed、修复仅限数学段（不动行内代码/正文/`~~~` 围栏）、B44 不掩盖 B40、纯 PDF 检查不泄漏临时目录。

`tests/test_verifier_corpus.py` 包含 8 项测试：
- 4 项语料自测（含防 anchor rot 的非恒等变换检查）；
- 1 项严格性质测试（8 条当前必须 100% 成立的流/AST 性质，如 `stream_pass_iff_sequence_equal`、字体别名不变量、AST 合法文法可解析率、等价变换规范化一致等）；
- 2 项基线账本完整性与 `compare_against_baseline` 元测试（验证“回归会被抓到、已知失败修好会报 XPASS、未入账新失败案例算回归”）；
- 1 项 smoke 基准回归门禁（无 TeX 引擎的环境自动 skip）。

### 4.3 编译缓存与 Windows 并发说明

`benchmark.py` 的 `compile_cached` 按源文件内容哈希缓存编译产物，传入 `-no-shell-escape` 并**最多编译 4 遍直到交叉引用解析完毕**，同时用全局锁串行调用 TeX 引擎（避免 Windows 下并行 `pdflatex`/`xelatex` 写 aux 冲突或驱动崩溃被误报成验证器 B41/H5）。缓存目录默认为 `out/verifier_corpus_cache`（已被 `.gitignore` 忽略），可用 `--cache-dir` 或环境变量 `VERIFIER_CORPUS_CACHE` 覆盖。

## 5. 基线账本（Baseline Ledger）机制

在验证器自身仍有已知缺陷的情况下，如果要求“所有测试 100% 通过才能提交”，就只有两条死路：要么把测试删到只剩简单的，要么把门禁关掉。

因此我们采用半导体/编译器测试常见的 **ledger（账本）** 做法：

- `tests/verifier_corpus_baseline.json` 中，`met_expected: true` 的条目是**必须通过**的防线，一旦变 false 立即判为 `new_regressions`（硬门禁失败）。
- `met_expected: false` 的条目是**已确认的已知缺陷（相当于 XFAIL）**，允许暂时继续失败，但会计入 `known_failures_still_open`。
- 已知缺陷被修好（变 true）时**不算回归**，而是列入 `xpass_fixed_known_failures` / `fixed_adversarial` / `improved_properties`，提示开发者更新账本锁死胜利果实。
- 属性测试按 `min_passed` 设下限：通过率下降是回归，通过率上升记入 `improved_properties`。

## 6. 基准演进：首轮问题基线 → P0 安全修复后（2026-12-24）

### 6.1 首轮基线（P0 修复前）

首轮全量暴露出的隐藏问题（已全部记入初版账本 XFAIL）：

- 基线自一致性：`self_identity` 16/16、`independent_recompile` 16/16，但 `ref_tex_self_ast` 仅 **15/16**（`amsmath_grids` 同一源码 AST 自比失败）。
- 蜕变不变量仅 **3/11（27.3%）**：分页页码过滤、`\(...\)` 抽取、宏未展开 AST 硬杀、无关嵌套矩阵连坐、连字 token 粒度等。
- 核心故障 kill 率 **12/17（70.6%）**，**5 例漏检进 H1 假 PASS**（中文黑体变宋体得 100 分；丢 1/4 图、部分丢图、同尺寸换图、少 1 个填充圆因对象计数 25% 容差全部漏检）；软 bin 精确率仅 **47.1%**。
- 超 8000 token 的均匀低熵流因 `autojunk` 把高频字当噪声丢弃，单字修改精确定位 **0/40**；对抗测试 8/8 复现预期已知缺陷。

### 6.2 P0 修复后（当前账本）

P0 修复了 5 项核心安全问题（另附分页页码/右边距度量与换序归因修复），全量 79 案例实测对比：

| 指标 | 修复前 | P0 修复后 | 关键原因 |
|---|---:|---:|---|
| 基线自一致性 | 16/16 · 16/16 · 15/16 | **16/16 · 16/16 · 16/16** | `ref_tex` AST 差异在 PDF 匹配时记 `source_style_diff` 而非硬杀 |
| 蜕变不变量 | 3/11 (27.3%) | **8/11 (72.7%)** | 分页页码在正文外边缘也能识别过滤、右边距改全文档逐行右端点中位数、宏/定界符源码差异不再误杀 |
| 核心故障 kill 率 | 12/17 (70.6%) | **16/17 (94.1%)** | 图片 dHash+RGB 逐对象匹配、矢量/rule/链接近零丢失；只剩 CJK SimHei 未识别为粗体 1 例 |
| 核心故障软 bin 精确率 | 47.1% | **94.1%** | 换序 `same_multiset` 优先判 B42、`B45` 优先级提到 15 |
| 细微语义探测 kill 数 | 2/3 | **3/3**（方案 A 后软 bin 精确率也由 2/3 升至 **3/3**） | 超链接丢失等细微变异均不再漏检；方案 A 角色门禁使 `inline_sup_end_to_sub` 主 bin 归为 B43 |
| 均匀低熵大流单字定位 | 0/40 | **40/40** | 移除 `autojunk`，改用公共前后缀 + 锚点分块对齐 |
| 对抗项通过数 | 0/8 符合理想预期（8/8 复现缺陷） | **3/8 符合理想预期**（方案 A 后；其余 5 项为第二批已知缺陷） | 丢半数图片、纯换序判 B42、`²` NFKC 折叠已修复 |

P0 后共有 **11 个原 XFAIL 案例转为 PASS**、**0 个案例回归**；方案 A 修复第二轮新实证的 6 类 H1 假 PASS 后再次全量验证：**全量与 smoke 账本回归均为 0**，全量 `unittest discover` 共 **95 项全部通过**，账本已更新并锁紧（`inline_sup_end_to_sub` 快照更新为 B43，`adv_unicode_superscript_not_plain_digit` 锁定为 true）。

仍保留的已知 XFAIL / 已知限制（第二批去特化/通用化计划）：

- 蜕变误杀 3 项：连字字形与独立字母粒度差异（`disable_ligatures`）、行尾断词连字符增删（`textwidth_narrower_prose`）、LM 字体下求和号阅读顺序差异（`swap_cm_to_lmodern`）。
- 核心漏检 1 项：`cjk_simhei_bold_to_simsun`（SimHei/黑体未识别为 `bold`；字体名正则对 `TimesNewRomanPS-BoldMT`、`CMBXTI10` 也有误判）。
- AST 解析器 6 组性质未全过（`array` 列说明、嵌套矩阵、`\(...\)` 抽取、`\text` 空格、相似度位置敏感性等），以及序号硬配对/双解析失败零分等比较器逻辑问题。
- 对抗项其余 5 项：Unicode 连字粒度、SimHei 样式、MD 代码 `$` 与货币 `$` 解析、`\\%` 注释剥离。
- 其他未修项：双栏阅读顺序无列切分、隔离编译不复制源目录图片/`\input` 外部资产与 lualatex 推断缺失、KaTeX 静态黑名单未接真实渲染、矢量/链接非丢失仍允许多出对象。

后续修复第二批时，目标是保持 `regression_count == 0`，让这些剩余 XFAIL 继续转为 XPASS 并再次收紧账本。
