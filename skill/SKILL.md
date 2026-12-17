---
name: latexpdf2tex
description: 用本地 latexpdf2tex 包把“LaTeX 生成的 born-digital PDF”逆向还原为 LaTeX / Markdown / 报告，并做逐字形 roundtrip 验证。只适用于 LaTeX 引擎生成的 PDF，不适用于扫描件或任意 PDF。
whenToUse: 当用户要求把 PDF 还原为 LaTeX/TeX 源码、PDF 反编译、从 LaTeX 生成的讲义/论文恢复数学公式与结构、或验证 LaTeX→PDF 的等价重建时，先调用 latexpdf2tex；不要先用 OCR/视觉模型或 pdftotext 猜公式。
user-invocable: true
---

# latexpdf2tex：LaTeX 生成 PDF 的确定性逆向

包已用 editable install 装在当前 Python 环境；任意目录可用
`python -m latexpdf2tex`（本机 `Scripts` 目录不在 PATH，故优先用 `-m`）。

## 先检查范围

```powershell
python -m latexpdf2tex inspect "<pdf>"
```

只有 producer/creator 表明由 `pdfTeX` / `XeTeX` / `LuaTeX` / `dvipdfmx` 等
TeX 引擎生成时才继续。`NotLatexGeneratedError` / 非零退出说明它不是
LaTeX 生成的原生数字 PDF——不要把它当 OCR 工具继续跑，直接告诉用户
不在支持范围。

## 转换

```powershell
python -m latexpdf2tex convert "<pdf 或目录>" --out "<新输出目录>" --name "<可选 stem>"
```

- 只选用户指定的 `Lecture*.pdf` 等输入；不要连带处理同一目录里无关的原书 PDF。
- 输出：`<stem>.tex`、`<stem>.md`、`<stem>.report.json`、`<stem>.verify.pdf`。
- 已有文件不覆盖：输出放新目录或新前缀。
- CLI 退出 0 才算通过；非 0 表示被拒绝、编译失败或 roundtrip 未通过。

## 必须读报告，不要只信退出码

读 `<stem>.report.json` 的：

- `summary.roundtrip_passed` 与 `summary.roundtrip_verdicts`；
- `verification.pages[*].verdict` / `max_offset_pt` / `mismatch_count`；
- 每页 `warnings`、`math[*].unresolved` / `unknown_nodes`；报告的 bbox 是
  页面左上角坐标。

通过标准是逐页字形（字符、字体、字号、位置）和 rule 在公差内一致
（默认 1.75 TeX pt，约 0.6 mm）。若 `roundtrip_passed == false`，如实报告
失败的页和偏移，不要把 `.tex/.md` 说成已完成。需要人工复查时指出 page/bbox。

独立验证已有重建：

```powershell
python -m latexpdf2tex verify "<original.pdf>" "<rebuilt.pdf>"
```

## 当前能力与边界

- 能处理：普通正文、标题、定理/列举、行内/行间公式、分式、上下标、
  大型运算符、根号、矩阵、重音、简单 Xy-pic 三角交换图。
- 不能保证：复杂 TikZ/pgfplots 等矢量图、图片、任意 Xy-pic 图、自定义字体、
  多栏/复杂版式。复杂 TikZ 测试目前会 roundtrip 失败（CHECK 退出 1），
  不要声称支持；需要向用户说明未解决并引用报告。
- 不恢复原 `.tex` 源码；LaTeX→PDF 多对一，只产出一个可编译的等价代表。
- 这是本地包，不依赖 DSH；没有需要批准的网络/云端步骤。

