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
| `content` | 阅读顺序文本/数学符号流 | 忽略换行、分页、页眉页脚（重复行/页码）与字体名；漏、多、替换即失败 |
| `formula` / `spatial` | 公式脚本偏移诊断 + 可选源码 AST 对比 | `ref_tex` AST 默认硬门禁；PDF 脚本空间偏移在 `ai_read`/`visual` 默认只告警（`facsimile` 硬门禁） |
| `style` | 逐 token 样式类别 | `(weight, slant, family, caps, size_tier)`；字体族折叠（CMBX≈LMRoman-Bold）；另报粗体/斜体保持 F1 |
| `objects` | 图片、曲线/填充/直线路径、rule、链接 | 容差计数与面积比；抓静默丢图/丢 TikZ/丢表格线 |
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
* 页面上/下 9% 边缘区域内，跨页重复出现或形似页码的行标记 `marginal` 排除出内容比对，并在 `streams.*.marginal_tokens` 计数。
* 数学字母 Unicode（粗体/斜体/双线体/无衬线/等宽等区块）用 NFKC 取基础字符，把样式折进样式签名；`ℝ` 等 letterlike 映射为 `R` + `bb`。`∶`/`∣`/`⩽`/`⩾` 做同义符号归一；**破折号不做折叠**。
* 内容对齐用 `SequenceMatcher`；当序列完全相等直接走 O(N) 快路径，超长流（>8000）开启 `autojunk` 防止二次复杂度。

### 样式类别与字号档

* `weight`：`normal`/`bold`；`slant`：`roman`/`italic`；`family`：`serif`/`sans`/`mono`/`bb`/`frak`/`script`；`caps`：小型大写。
* `size_tier` 按相对正文字号比例：`<0.58` scriptscript、`<0.85` script、`≤1.10` body、`≤1.35` medium、`≤1.70` large、其余 huge。因此 7.67pt 与 8.00pt（相对 11pt 正文）同为 `script`。

### 公式 AST（`mathast.py`）

* 解析分组、上下标（`Script`）、`\frac`/`\dfrac`/`\tfrac`（`Frac`）、`\sqrt` 含可选根指数（`Sqrt`）、矩阵/数组环境（`Grid`）、一般环境（`Env`）、`\text`/`\mathrm` 等样式包裹（`Style`）与命令别名（`\le`≈`\leq`、`\ne`≈`\neq`、`\to`≈`\rightarrow` 等）。
* 忽略 `\left`/`\right` 尺寸修饰与 `\label`/`\nonumber` 元数据。
* 提供 `--ref-tex` 时输出公式数量、exact 公式数/率、AST 标签多重集 Dice 相似度均值。解析失败计入 `parse_error_count`。
* **诚实边界**：内置 AST 是轻量解析器，未覆盖所有自定义宏与高级排版；其自检解析率（`formula_ast`）**默认不硬门禁**，可用 `formula_ast_parse_gate=true` 开启。

### 对象容差与版面风格

* 对象计数容差：`max(min_abs, 25% × max(a,b))`；图片更严（`min_abs=1`、20%，面积比需在 0.35–2.5）。
* `layout_style` 比较行距/正文比（差 ≤0.20）、左右边距/页宽比（差 ≤0.06）、字号层级分布 L1/2（≤0.18）与字族分布（≤0.20）。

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

当前首轮全量基线暴露的主要已知缺陷（已纳入账本 XFAIL，供后续 P0 与去特化修复对照）：
- 蜕变不变量通过率仅 **3/11**（分页页码过滤、`\(...\)` 抽取、宏未展开 AST 硬杀、嵌套矩阵连坐、连字 token 粒度等）。
- 核心故障 kill 率 **70.6%（12/17）**，**5 例漏检进 H1 假 PASS**（中文黑体变宋体得 100 分；丢 1/4 或 1/2 图片、同尺寸换图、丢 1/5 矢量填充圆因对象计数容差全部漏检）；软 bin 精确率仅 **47.1%**。
- 自比基线 `ref_tex_self_ast` 仅 **15/16**（`amsmath_grids` 源码 AST 自比失败）；超过 8000 token 的均匀低熵流因 `autojunk` 导致大流单字精确定位 **0/40**。

## 7. 下一步路线（验证器继续做大做强）

1. **PDF-only 公式结构抽取**：在保持重排鲁棒的前提下恢复分式/矩阵/定界符的局部结构，减少目前对 `--ref-tex` 的依赖。
2. **更多自动重测动作**：扩展 `repair.py` 到可证明保守的 TeX 数学规范化（在安全测试覆盖后开启），并接入局部区域重测。
3. **渲染风格/图像语义增强**：矢量路径 bbox 重叠度比对、图片内容哈希匹配（容忍压缩/缩放）、颜色与背景框检查。
4. **真实基准标定**：在公开 arXiv TeX 源码+PDF 对上跑 `verify-batch`，校准各 profile 的 prime/降级阈值与权重，发布良率曲线。
5. **CI 与性能**：批量并行、重复流快路径扩展、JSON schema 文件发布；待主人解冻转换器后再讨论 `convert` 接入。
