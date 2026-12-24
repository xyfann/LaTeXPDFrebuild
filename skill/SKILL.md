---
name: latexpdfrebuild
description: 本机 latexpdfrebuild 工具（不用 OCR）：对 TeX 引擎生成的原生 PDF 做确定性重建（单栏 LaTeX→TeX/MD，不支持扫描件/双栏/TikZ 重建）以及独立的验证器 v2 验收（verify-doc / verify-batch，按字符流、上下标角色、样式类别、图片/链接与源码语法硬门禁并给出 H1–H5/Bxx 分 bin）。
user-invocable: true
---

# latexpdfrebuild：LaTeX 原生 PDF 重建与验证器 v2 验收（实验性 CLI）

包通过命令 `python -X utf8 -m latexpdfrebuild` 调用（优先用 `-m`，不依赖 `Scripts` 是否在 PATH；若当前解释器报 `No module named 'pdfmath'` 或找不到包，改用装有本包依赖的解释器运行，例如 `py -3.14 -X utf8 -m latexpdfrebuild ...`）。

本工具分两部分，**不要把两者的能力和限制混为一谈**：
1. **验证器 v2（`verify-doc` / `verify-batch` / `verify-selftest`）**：独立于转换器，适合验收任意管线产出的 TeX 系 PDF、`.tex` 和 `.md`（容忍换行、分页与字体名差异，但严查文字/公式上下标/样式类别/对象丢失）。仅用于 TeX 引擎生成的 PDF。
2. **转换器（`inspect` / `convert`）**：实验性的单栏布局重构，范围较窄（见文末“转换器能力与边界”）。

## 先检查范围

```powershell
python -X utf8 -m latexpdfrebuild inspect "<pdf>"
```

只有 producer/creator 表明由 `pdfTeX` / `XeTeX` / `LuaTeX` / `dvipdfmx` 等
TeX 引擎生成时才继续。`NotLatexGeneratedError` / 非零退出说明不在支持范围。

## 验证器 v2（验收重建 PDF / TeX / MD）

```powershell
# 已有重建 PDF（推荐同时给 tex/md 做源码审计）：
python -X utf8 -m latexpdfrebuild verify-doc "<原.pdf>" "<重建.pdf>" --tex "<重建.tex>" --md "<重建.md>" --profile ai_read --save-json "<report.json>" --html "<report.html>"

# 只有重建 .tex，让验证器在独立目录自动编译（默认 2 遍，禁 shell-escape）再比对：
python -X utf8 -m latexpdfrebuild verify-doc "<原.pdf>" --tex "<重建.tex>" --engine xelatex --html "<report.html>"

# 批量按 ATE 良率验收（默认要求 final_yield >= 1.0 才退出 0）：
python -X utf8 -m latexpdfrebuild verify-batch "<manifest.json>" --min-yield 1.0 --out "<batch.json>"
```

**验收判读纪律**：
- 唯一交付通过判据是报告里 `summary.passed == true`（等价于 `hard_bin == "H1"` 且硬门禁全过且无未执行项），CLI 对应退出码 0。不要只看 `scores.composite` 接近 100 就说通过（漏检/结构缺陷也可能高分）。
- 非 H1 时读 `binning.hard_bin`、`binning.soft_bin`（主因码）、`binning.title` / `action`（建议动作）和 `binning.secondary_bins`：
  - `H2` 条件交付（如 `B20` 版面风格漂移、`B23` 有检查未执行 `not_run`）——如实告知用户哪些降级或未测；
  - `H3` 可修复后重测（如 `B30` Markdown 数学 KaTeX 风险）——可加 `--retest` 让验证器只在数学段内做保守规范化重测（不改原 `.md`）；
  - `H4` 硬不良（如 `B40` 字符错、`B41` 漏字或词间空格粘连、`B42` 阅读顺序、`B43` 上下标角色翻转、`B45` 丢图/图换位/改链接、`B47` 粗斜体丢失、`B49` 指定的 tex/md 路径不存在）——不可直接交付；
  - `H5`（`B90/B91` 输入非 TeX 系或损坏，`B99` 验证器自身异常）——测试无效，先解决输入或环境问题，不算转换器错。
- 显式传了不存在的 `--tex`/`--md`/`--ref-tex` 路径不会静默放过（分别报 B49 或 B23 not_run），确保路径真实有效再解读结果。
- 验证器 v2 的已知限制：默认按全页行聚类（**双栏文档重排可能交错误判**，未做分栏切分）；隔离编译暂不复制源目录外部图片/`\input` 子文件/本地 `.sty`（有外部资产时先在外部编译出 PDF 再作为 `rebuilt.pdf` 传入）；SimHei 黑体未映射粗体（去掉黑体加粗仍有极个别漏检）；连字字形与断词连字符差异可能误杀。

## 转换

```powershell
python -X utf8 -m latexpdfrebuild convert "<pdf 或目录>" --out "<新输出目录>" --name "<可选 stem>"
```

- 只选用户指定输入，不要连带处理目录里无关文件。
- 输出：`<stem>.tex`、`<stem>.md`、`<stem>.report.json`、`<stem>.verify.pdf`。
- 已有文件不覆盖：输出放新目录或新前缀。

## 读取报告验收

读 `<stem>.report.json` 的：

- `summary.semantic_passed` / `summary.semantic_verdicts`（数学语义与规则一致性）；
- `summary.roundtrip_passed` / `summary.roundtrip_verdicts`（1.75pt 严格几何一致）；
- `summary.md_defects` / `markdown_audit`（MD 公式/矩阵/括号自检）；
- 每页 `warnings`、`math[*].unresolved`。若未通过，如实报告页码与失配数。

## 转换器能力与边界（仅 `inspect`/`convert`）

- 适用：单栏 `CM` / `LM` / `ctex` 中文数学 PDF，含分式、上下标、大算符、根号、矩阵、`cases`、`\xymatrix` 交换图及网格/三线表格转 MD。
- 实验性部分适配：`unicode-math`（`LatinModernMath`，复杂根号仍可能失真）。
- 不支持：扫描件/非 LaTeX PDF、双栏论文、Beamer、`tikz-cd`/Ti*k*Z/插图、`newpxmath` 等商业/独立编码字体。
- 不恢复原 `.tex` 源码，只生成可编译的等价表示。
