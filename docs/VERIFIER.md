# Verifier v2 — 独立多维验收与 ATE 分 bin

状态：**第一里程碑完整实现并测试**（`latexpdfrebuild.verification` 包，CLI 命令 `verify-doc` / `verify-batch` / `verify-selftest`）。
旧版逐页几何验证器 `latexpdfrebuild.verify` 以及转换器（`analyze.py`/`emit.py`/`markdown.py`/`document.py`）**保持不动**，`convert` 仍走旧验收链路。

## 1. 验收原则

产品目标（2026-12-23 明确）：

1. 给 AI 读：重建 LaTeX/Markdown 省 token、语义正确、公式与文字零错；不用 OCR。
2. 给人看：重建 PDF 与 MD 预览排版风格/样式/公式接近原 PDF；**换行、分页、页数多一页少一页无所谓**；字体族不必完全一致，但粗体/斜体/正常体等样式类别必须区分。

因此 v2 不做逐页逐像素/逐坐标 exact，而分六个维度测量：

| 报告字段 | 测什么 | 关键口径 |
|---|---|---|
| `content` | 阅读顺序文本/数学符号流 + 单词空格边界 | 忽略换行、分页、严格页眉页脚与字体名；漏、多、替换、词间空格粘连即失败；`²`/`₂` 不做普通数字 NFKC 折叠；页码只认数字/`Page N`/大写规范罗马数字且限制在页眉页脚边缘带 |
| `formula` / `spatial` | 公式脚本偏移诊断 + 可选源码 AST 对比 | 上下标角色翻转（sup↔sub）在全部 profile 默认硬门禁（`spatial_role_hard_gate=true`，`B43/H4`）；纯 `dy` 偏移在 `ai_read`/`visual` 只告警（`facsimile` 全量硬门禁）；`formula.status` 同步反映脚本门禁结果 |
| `style` | 逐 token 样式类别 | `(weight, slant, family, caps, size_tier)`；字体族折叠（CMBX≈LMRoman-Bold）；另报粗体/斜体保持 F1 |
| `objects` | 图片、曲线/填充/直线路径、rule、链接 | 图片 dHash+RGB 逐对象匹配 + 图片相对顺序不变量；矢量/rule/链接近零丢失 + 超链接 URI 目标非丢失；提取异常 fail-closed |
| `layout_style` | 行距比、左右边距比、字号层级分布、字族分布 | 页无关风格近似，超差进 H2 条件交付（`facsimile` 为 H4） |
| `artifacts` | `.tex` / `.md` 审计与 token 估算 | 语法平衡、语义环境统计、布局噪声密度、KaTeX 风险命令、公式 AST 解析率 |

报告还包含 `scores`（0–100 分项分与按 profile 加权的综合分）、`binning`（ATE 硬/软 bin，详见 [BINNING.md](BINNING.md)）、可选 `compile` 与 `retest` 信息，以及 `not_run` 列表。

## 2. 模块结构

```text
src/latexpdfrebuild/verification/
├── __init__.py        # 对外 API 导出
├── tokens.py          # 样式分类、数学字母折叠、阅读顺序流、页眉页脚识别、bbox
├── stream.py          # 内容流对齐（缺失/多余/替换/顺序）+ 样式比对 + 脚本偏移诊断
├── profile.py         # 对象清单（PyMuPDF images/drawings/links）与版式风格画像
├── mathast.py         # 轻量 LaTeX 数学 AST 解析器、公式抽取与 AST 对比（源码配对基准）
├── artifacts.py       # .tex/.md 语法、语义环境、布局噪声、KaTeX 风险与 token 估算
├── scoring.py         # 0–100 分项分与 profile 加权综合分
├── binning.py         # ATE 硬 bin/软 bin 定义、优先级仲裁、profile 阈值与 JSON 覆盖
├── compile.py         # 独立目录编译 .tex（不污染源码目录），超时与日志捕获
├── repair.py          # 保守的 Markdown 数学规范化修复（不改原文件）
├── batch.py           # 批量验证、FPY/Final Yield 与软 bin 帕累托
├── htmlreport.py      # 自包含 HTML 报告与页面 bbox 缺陷地图（单份/批量）
├── selftest.py        # 黄金基线 + 5 类受控变异 PDF 的验证器自校准
├── corpus_templates.py # 16 份自造跨引擎模板、11 条蜕变关系、20 个故障注入算子
├── fuzz.py            # 流对齐/AST 属性模糊测试（固定 seed）与对抗边界单元
├── benchmark.py       # 两遍以上编译缓存、verify-corpus 基准指标与基线账本对比、HTML/MD 报告
└── engine.py          # preflight -> 编译 -> 测量 -> 评分 -> 分 bin -> 重测 的总编排
```

## 3. CLI 用法

### 单份验证

```powershell
# 比较两份 PDF，并审计生成的 .tex/.md；输出 JSON 和带缺陷地图的 HTML
python -m latexpdfrebuild verify-doc original.pdf rebuilt.pdf `
  --tex out\paper.tex --md out\paper.md `
  --profile ai_read --save-json out\v2.json --html out\v2.html

# 只有原 PDF 和重建 .tex：验证器在独立 work-dir 编译后再验证 PDF 与产物
python -m latexpdfrebuild verify-doc original.pdf --tex rebuilt.tex `
  --work-dir out\verify_work --engine pdflatex --html out\verify_work\report.html

# Markdown KaTeX 风险自动规范化后重测（首次分 bin 与最终分 bin 都记录）
python -m latexpdfrebuild verify-doc original.pdf rebuilt.pdf --md out\paper.md --retest

# 源码配对基准模式：提供原始参考 .tex 与重建 .tex，做公式 AST 精确/相似度比较
python -m latexpdfrebuild verify-doc original.pdf rebuilt.pdf --tex rebuilt.tex --ref-tex source.tex
```

退出码：默认仅最终硬 bin 为 `H1` 时返回 0；加 `--allow-conditional` 时 `H2` 也返回 0。

### 批量验证与良率

支持 JSON manifest（每项 `{original, rebuilt, tex?, md?, ref_tex?, name?, engine?}`），或目录 + `--rebuilt-dir`：

```powershell
python -m latexpdfrebuild verify-batch manifest.json `
  --profile ai_read --retest --out batch.json --html batch.html --min-yield 0.95

python -m latexpdfrebuild verify-batch orig_dir --rebuilt-dir rebuilt_dir `
  --tex-dir rebuilt_tex_dir --md-dir rebuilt_md_dir --min-yield 0.9
```

### 验证器自检

```powershell
python -m latexpdfrebuild verify-selftest
python -m latexpdfrebuild verify-selftest --keep-dir out\selftest_pdfs --json
```

## 4. 关键算法说明

### 内容流与页眉页脚

* 用 pdfmath 抽取并应用 LM Type0 字体 ToUnicode 修正；空白字形忽略，XY-pic 空 Unicode 字形记为 `<XY>`。
* 每页按行聚类（基线差 `0.35*body`），从上到下、从左到右拼接，跨页直接串联 → 换行/分页变化不影响流。
* 页眉/页脚/页码识别（`mark_running_elements`）：位于页面上下 9% 区域内且跨页重复或形似页码的行标记 `marginal`；另外若某行位于正文块外侧超过约 3 行行距（`max(3*body, 24pt)`）且是跨页重复行或形似页码（含 `Page 1`、`1 / 10` 等），同样标为 `marginal`——因此大下边距导致页码远离正文（如 20% 页高）时仍能被正确过滤；整页只有页码的空白页也会被过滤。紧邻正文的独立数字内容行不会被误删。
* 数学字母 Unicode（粗体/斜体/双线体/无衬线/等宽等区块）用 NFKC 取基础字符，把样式折进样式签名；`ℝ` 等 letterlike 映射为 `R` + `bb`。`∶`/`∣`/`⩽`/`⩾` 做同义符号归一；**破折号不做折叠**。
* 内容对齐**不使用 difflib `autojunk`**（其会把 >8000 token 流中的高频字符全部当垃圾丢弃，导致大流单字修改报出上千处替换）：序列相等走 O(N) 快路径；否则用“公共前后缀裁剪 + 同偏移 k-gram 锚点优先 + 通用采样锚点 + 小子区间精确 `SequenceMatcher(autojunk=False)`”的线性锚点分块算法。12k 均匀低熵流改 1 字可精确定位为 1 处替换，12k 流两处修改定位为 2 处替换。

### 样式类别与字号档

* `weight`：`normal`/`bold`；`slant`：`roman`/`italic`；`family`：`serif`/`sans`/`mono`/`bb`/`frak`/`script`；`caps`：小型大写。
* `size_tier` 按相对正文字号比例：`<0.58` scriptscript、`<0.85` script、`≤1.10` body、`≤1.35` medium、`≤1.70` large、其余 huge。因此 7.67pt 与 8.00pt（相对 11pt 正文）同为 `script`。

### 公式 AST（`mathast.py`）

* 解析分组、上下标（`Script`）、`\frac`/`\dfrac`/`\tfrac`（`Frac`）、`\sqrt` 含可选根指数（`Sqrt`）、矩阵/数组环境（`Grid`）、一般环境（`Env`）、`\text`/`\mathrm` 等样式包裹（`Style`）与命令别名（`\le`≈`\leq`、`\ne`≈`\neq`、`\to`≈`\rightarrow` 等）。
* 忽略 `\left`/`\right` 尺寸修饰与 `\label`/`\nonumber` 元数据。
* 提供 `--ref-tex` 时输出公式数量、exact 公式数/率、AST 标签多重集 Dice 相似度均值。解析失败计入 `parse_error_count`。
* **源码 AST 差异不再在 PDF 已匹配时硬杀**：当 PDF 的内容、样式与对象门禁均已通过时，源码层 AST 差异（宏写法如 `\R` vs `\mathbb{R}`、`$...$` vs `\(...\)`、解析器覆盖不足）记 `formula.ref_tex.status = "source_style_diff"`，写入 `summary.warnings` 与 `summary.source_style_diff=true`，不计入硬门禁、不触发 `B44`，也不拉低 formula 分。只有 PDF 本身不匹配时，源码 AST 差异才作为 `B44` 失败依据。
* **诚实边界**：内置 AST 是轻量解析器，未覆盖所有自定义宏与高级排版；其自检解析率（`formula_ast`）**默认不硬门禁**，可用 `formula_ast_parse_gate=true` 开启。

### 对象容差与版面风格

* **图片逐对象匹配**：对每个放置记录页面 bbox、精确摘要（sha1）与感知签名（64 位 dHash + 平均 RGB），按签名贪心一对一匹配；支持重缩放（单对面积比 0.25–4.0）与重新编码，能识别丢图（丢 1/4 也失败）、同尺寸换图内容与重复放置；不再用全局 25% 计数容差。
* **矢量/rule/链接近零丢失**：曲线/填充/直线矢量路径、rule（分数线、表格线）、超链接与注解要求重建侧数量**不得少于**原始侧（`rebuilt >= original`，允许一条路径拆成多条，不允许丢失 1 个填充圆或 1 条分数线或 1 个超链接）。`objects.passed` 纳入 links/annots 与 rules。
* **bin 优先级**：`B45`（对象丢失）优先级提升到 15（在通用内容错/换序 `B40`/`B41`/`B42` 之前），使“删分数线导致内容顺序也变化”时主因归为 `B45`。
* `layout_style` 比较行距/正文比（差 ≤0.20）、左边距/页宽比（差 ≤0.06，按页最小值再取中位）、右边距/页宽比（差 ≤0.06，**按全文档逐行右端点比值取中位数**，避免短尾页/末行缩短把右边距拉偏）、字号层级分布 L1/2（≤0.18）与字族分布（≤0.20）。
* **独立编译（`compile.py`）**：默认连续编译 **2 遍**（如日志仍提示 `Rerun`/未解析引用则最多追加 1 遍，共至多 3 遍），保证 `\ref`/`\pageref` 不残留 `??`；显式加 `-no-shell-escape` 禁用 shell escape；每次编译前清理旧 `.pdf/.aux/.log` 等，避免失败重编复用旧 PDF。
* **分 bin 安全不变量**：`summary.passed` 必须同时满足 `hard_gates_passed=true` 与 `hard_bin=="H1"`；`bin_hard_overrides` 中任何把失败软 bin 映射到 `H1` 的尝试会被忽略并记入 `binning.override_warnings`（无法通过覆盖把失败项洗成良品）。

### Token 估算

无外部 tokenizer 时使用确定性的相对估算：CJK 每字 1 token，其他非 ASCII 1 token，LaTeX 控制词每个 1 token，ASCII 字母数字串 `ceil(len/4)`，连续标点/括号每 3 字符约 1 token。用于 MD vs TeX vs PDF 纯文本的相对比较，不等同具体模型分词器。

## 5. Python API

```python
from latexpdfrebuild.verification import verify_documents, verify_batch, run_selftest

report = verify_documents(
    "original.pdf", "rebuilt.pdf",
    tex_path="rebuilt.tex", md_path="rebuilt.md",
    profile="ai_read", retest=True,
)
print(report["summary"]["passed"], report["binning"]["label"], report["scores"]["composite"])

selftest = run_selftest()
assert selftest["passed"]
```

## 6. 高复杂度基准测试集（`verify-corpus`）

为了暴露小样本单元测试掩盖的特化与漏检问题，新增独立于转换器的 `verify-corpus` 命令（详见 [TESTING.md](TESTING.md)）：

- **16 份自造跨引擎模板**（`pdflatex` / `xelatex` / `lualatex`；CM 宏、newpx、libertine、newtx、xeCJK 宋黑楷、unicode-math、矩阵网格、4 张 PNG + TikZ 曲线、表格线、双栏、脚注链接、连字/断词散文、16k+ token 密集多页）。
- **11 条蜕变不变量**（分页、纸高变化、`$...$`→`\(...\)`、宏展开、`\left/\right`、禁用连字、字体替换、行宽断词等），期望仍判 H1 或内容/样式通过。
- **20 个故障注入变异**（17 core + 3 subtle），用真实编译后的 PDF 测量 kill rate、H1 假 PASS 漏检率、验证器自身错误率（H5）与软 bin 精确率。
- **属性模糊与对抗单元**：Levenshtein 距离界、pass⟺序列相等、字体别名不变量、AST 解析/等价/抽取/相似度性质，以及 8 个对抗边界单元。
- **基线账本**：`tests/verifier_corpus_baseline.json` 把已知缺陷记为 XFAIL（跟踪 `min_passed`），只允许新修复（XPASS）而不允许任何已通过的 case 退化。

```powershell
python -m latexpdfrebuild verify-corpus --smoke `
  --baseline tests\verifier_corpus_baseline.json `
  --json-out out\verify_corpus_smoke.json --html out\verify_corpus_smoke.html

python -m latexpdfrebuild verify-corpus `
  --baseline tests\verifier_corpus_baseline.json `
  --json-out out\verifier_corpus_full.json `
  --html out\verifier_corpus_report.html --md out\verifier_corpus_report.md
```

当前基准结果（**P0 + 方案 A 安全修复后**，2026-12-24 全量 79 案例，`harness_issues=0`，全量与 smoke 均 **0 账本回归**）：

| 指标 | P0 修复前（首轮问题基线） | P0 修复后 | 方案 A 后（当前） |
|---|---:|---:|---:|
| 基线自一致性 `self_identity` / `independent_recompile` / `ref_tex_self_ast` | 16/16 · 16/16 · 15/16 | 16/16 · 16/16 · 16/16 | **16/16 · 16/16 · 16/16** |
| 蜕变不变量通过率 | 3/11 (27.3%) | 8/11 (72.7%) | **8/11 (72.7%)** |
| 核心故障 kill 率 | 12/17 (70.6%) | 16/17 (94.1%) | **16/17 (94.1%)** |
| 核心故障漏检进 H1 假 PASS | 5 | 1 | **1**（CJK SimHei 黑体变宋体） |
| 核心故障软 bin 精确率 | 47.1% | 94.1% (16/17) | **94.1% (16/17)** |
| 细微语义探测 kill 数 / 软 bin 精确率 | 2/3 / — | 3/3 / 66.7% | **3/3 / 100% (3/3)** |
| 大流单字精确定位（均匀低熵流 40 次） | 0/40 | 40/40 | **40/40** |
| 对抗项符合理想预期 | 0/8 | 2/8 | **3/8** |

方案 A 新增关闭的 `H1` 假 PASS 盲区（均由 `tests/test_verifier_v2_plan_a.py` 16 项红灯测试先行复现后修绿）：
1. **同行上下标角色翻转**（`x²`→`x₂` 且阅读顺序不变）：此前 `ai_read`/`visual` 给 `H1/B11`，现全部 profile 判 `H4/B43` 且 `formula.status="fail"`。
2. **页码正则吞孤立正文行**：旧正则 `[\divxlcdm...]` + `IGNORECASE` 会把 `x`、`Civil`、`mix`、`2024` 当页码，原 PDF 滤掉后重建整行丢失仍给 `H1`。现只认严格数字/`Page N`/大写规范罗马数字（≤CCCXCIX），非 9% 区还需位于上下 22% 页边带且远离正文块并使用更严的小整数形式。
3. **显式传入不存在的 `tex_path`/`md_path`/`ref_tex_path` 仍 H1**：前两者现记 `artifacts.missing_paths` 并触发新增 `B49/H4`；`ref_formula` 未执行进 `not_run` 时禁止 `B10/B11`，给 `B23/H2`。批量 `--md-dir`/`--tex-dir` 缺文件时不再静默省略该文件，避免虚增 Final Yield。
4. **词间空格消失与 `²` NFKC 折叠**：`hello world`→`helloworld` 通过词边界三态（空格/紧贴/模糊不判）比对识别并归 `B41`（`word_space_boundary`），换行重排不受影响；`²`/`₂` 等上下标数字退出 NFKC 折叠（修复 `adv_unicode_superscript_not_plain_digit`）。
5. **图片换位与超链接改址**：图片配对后增加“不同图片相对阅读顺序不变量”（对同组相同图片去重防误伤，容忍跨页/横竖重排），左右互换图位置触发 `B45`；超链接增加 URI 多重集非丢失，改 URL 触发 `B45`。
6. **对象提取异常 fail-closed 与脚本角色多重集平衡**：`inventory_pdf` 不再静默 `pass`，任何页面对象提取异常记入 `extraction_errors` 并判 `objects.passed=False`；`spatial.passed` 同时要求 `role_counter_equal`（仅正文匹配时硬卡该多重集，避免普通丢字抢 B43 归因）。

附带工程与归因修复：`repair.py` 规范化正则只在 `$...$`/`$$...$$`/`\[...\]`/`\(...\)` 数学片段内执行，绝不修改行内代码或普通正文；纯 PDF 对比不再创建临时 `work_dir`（清除了系统 Temp 中历史累积的 1448 个空泄漏目录）；PDF 正文/对象同时失败时 `B44` 优先级从 11 动态降为 24，不再掩盖 `B40` 正文错字主因；`inline_sup_end_to_sub` 主 bin 由 `B42` 正确归为 `B43`。

P0 已修复的 11 项账本 XFAIL 保持全 PASS，无退化。仍作为账本 XFAIL / 已知限制跟踪的剩余项（第二批去特化/通用化范围）：
- 蜕变误杀 3 项：`disable_ligatures`（`ffi` 连字字形 vs `f`+`f`+`i` 字符粒度）、`textwidth_narrower_prose`（行尾断词连字符 `-` 增删）、`swap_cm_to_lmodern`（LM 数学字体下 `∑` 阅读顺序差异）。
- 核心漏检 1 项：`cjk_simhei_bold_to_simsun`（`SimHei`/黑体尚未映射为 `bold`，去掉 `\textbf` 仍得 100 分；同类名字正则问题还包括 `TimesNewRomanPS-BoldMT` 与 `CMBXTI10` 粗斜体识别）。
- AST 解析性质：`array` 列说明 `{ccc}` 混入单元格（0/4）、嵌套矩阵解析（0/3）、`\(...\)` 抽取与 verbatim 屏蔽（1/3）、`\text{}` 空格（0/1）、`\frac{a}{b}` vs `\frac{b}{a}` 标签多重集相似度 1.0（2/5），以及公式序号硬配对、双解析失败同式也得 0 相似度等比较器逻辑缺陷。
- 第二轮复查确认但留待后续批次的项：双栏阅读顺序跨栏交错（无分栏切分）、隔离编译不复制源目录外部图片/`\input`/本地宏包且引擎自动推断不含 `lualatex`、MD 行内代码与货币 `$` 解析、`\\%` 注释反斜杠奇偶、KaTeX 静态黑名单而非真实渲染、`formula` 源码相似度中 Dice 占 65% 权重。

## 7. 下一步路线（验证器继续做大做强）

1. **第二批去特化/通用化**：字符级内容比对（连字拆字/行尾断词连字符容忍）、CJK 黑体/伪粗体与缩写粗斜体字体识别、AST 解析器修复（`array` 列说明、嵌套环境、`\(...\)`、`\text` 空格、位置敏感相似度）、MD 代码与货币 `$` 解析、KaTeX 真实渲染校验。
2. **PDF-only 公式结构抽取**：在保持重排鲁棒的前提下恢复分式/矩阵/定界符的局部结构，减少目前对 `--ref-tex` 的依赖。
3. **更多自动重测动作**：扩展 `repair.py` 到可证明保守的 TeX 数学规范化（在安全测试覆盖后开启），并接入局部区域重测。
4. **渲染风格/图像语义增强**：矢量路径逐对象 bbox/签名对应、颜色与背景框检查；当前图片已支持 dHash + 平均 RGB 逐对象匹配。
5. **真实基准标定**：在公开 arXiv TeX 源码+PDF 对上跑 `verify-batch`，校准各 profile 的 prime/降级阈值与权重，发布良率曲线。
6. **CI 与性能**：批量并行、重复流快路径扩展、JSON schema 文件发布；待主人解冻转换器后再讨论 `convert` 接入。
