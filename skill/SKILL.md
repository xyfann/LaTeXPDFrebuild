---
name: latexpdfrebuild
description: 本地装有实验性小工具 latexpdfrebuild（能力有限）：仅适合将传统单栏 LaTeX 数学 PDF 转成 TeX/MD，不支持扫描件、双栏、TiKZ 或商业字体。
user-invocable: true
---

# latexpdfrebuild：单栏 LaTeX PDF 的确定性逆向（实验性 CLI）

包已装在当前 Python 环境，仅在任务明确属于传统单栏 LaTeX PDF 逆向时按需调用
`python -X utf8 -m latexpdfrebuild`（本机 `Scripts` 不在 PATH，优先用 `-m`）。

## 先检查范围

```powershell
python -X utf8 -m latexpdfrebuild inspect "<pdf>"
```

只有 producer/creator 表明由 `pdfTeX` / `XeTeX` / `LuaTeX` / `dvipdfmx` 等
TeX 引擎生成时才继续。`NotLatexGeneratedError` / 非零退出说明不在支持范围。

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

## 当前能力与边界

- 适用：单栏 `CM` / `LM` / `ctex` 中文数学 PDF，含分式、上下标、大算符、根号、矩阵、`cases`、`\xymatrix` 交换图及网格/三线表格转 MD。
- 实验性部分适配：`unicode-math`（`LatinModernMath`，复杂根号仍可能失真）。
- 不支持：扫描件/非 LaTeX PDF、双栏论文、Beamer、`tikz-cd`/Ti*k*Z/插图、`newpxmath` 等商业/独立编码字体。
- 不恢复原 `.tex` 源码，只生成可编译的等价表示。
