"""Self-authored LaTeX templates and deterministic transformations for verifier benchmarks.

All templates here are written from scratch for testing and are safe to
redistribute.  They span pdfTeX, XeLaTeX and LuaLaTeX, multiple math font
families, CJK fonts, grids, rules, vector/raster objects, links, multi-column
and dense multi-page documents.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

GEOMETRY = r"\usepackage[a4paper,textwidth=118mm,textheight=205mm,top=22mm,left=24mm]{geometry}"


@dataclass(frozen=True)
class Template:
    id: str
    title: str
    engine: str
    domain: str
    tex: str
    tags: tuple[str, ...] = field(default_factory=tuple)


def _dense_multipage_tex() -> str:
    body: list[str] = [
        r"\documentclass[11pt]{article}",
        GEOMETRY.replace("textheight=205mm", "textheight=215mm"),
        r"\usepackage{amsmath,amssymb}",
        r"\pagestyle{headings}",
        r"\raggedbottom",
        r"\begin{document}",
        r"\section{Dense verification benchmark}",
    ]
    words = [
        "structure", "spectrum", "operator", "invariant", "correspondence",
        "approximation", "homomorphism", "subspace", "criterion", "boundary",
    ]
    for i in range(1, 61):
        w1, w2 = words[i % len(words)], words[(i * 3) % len(words)]
        body.append(
            f"Paragraph {i}: we study the {w1} of the system with parameter "
            f"\\(p_{{{i}}}={i * 7}\\) and compare it with the {w2} associated to "
            f"$u_{{{i}}}+v_{{{i}}}$. This paragraph provides ordinary prose context "
            f"so that the document exceeds typical page thresholds and carries "
            f"running headers and page numbers throughout."
        )
        code = "QW37" if i == 18 else f"ZX{i:02d}"
        body.append(
            ("\\[ R_{%d} = \\frac{%da + %db}{%d} + \\sum_{k=1}^{n} \\frac{k^{2}}{%d + k} + \\mathrm{%s}. \\]")
            % (i, i, i + 3, i + 5, i, code)
        )
    body.append(r"\end{document}")
    return "\n".join(body)


TEMPLATES: list[Template] = [
    Template(
        id="cm_macro_alg", title="Computer Modern + custom macros + mixed delimiters",
        engine="pdflatex", domain="cm_macro",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{amsmath,amssymb,amsthm}" + "\n"
            r"\newcommand{\R}{\mathbb{R}}" + "\n"
            r"\newcommand{\norm}[1]{\lVert #1\rVert}" + "\n"
            r"\DeclareMathOperator{\Ker}{Ker}" + "\n"
            r"\newtheorem{theorem}{Theorem}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Linear maps and norms}" + "\n"
            r"\begin{theorem}[Norm estimate]\label{thm:main}For $x,y\in\R^{n}$ we have "
            r"$\norm{x+y}\leq \norm{x}+\norm{y}$ and $\Ker(T)$ is a subspace.\end{theorem}" + "\n"
            r"By Theorem~\ref{thm:main}, for inline $x^{2}$ and \(u^{2}+1\) we also check "
            r"\(a^{2}\), $b^{2}$, $\frac{p}{q}$, $\frac{u}{v}$, $\sqrt{n+1}$ and $\mathbb{R}\setminus\mathcal{A}$."
            r"Anchor superscript $\mathit{a}^{2}$." + "\n"
            r"\[ T(x) = \left(\frac{ax+b}{cx+d}\right)^{2}, \qquad S = \sum_{k=1}^{n}\frac{k^{2}}{n+1}. \]" + "\n"
            r"Sentinel code $\mathrm{QW37}$ is used for single-token mutation checks." + "\n"
            r"\subsection{Remarks}" + "\n"
            r"\begin{itemize}\item \textbf{Bold term} and \textit{italic term} in prose.\item $\alpha+\beta=\gamma$.\end{itemize}" + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("macros", "refs", "scripts", "bold", "italic"),
    ),
    Template(
        id="amsmath_grids", title="amsmath grids, array column specs and nested matrices",
        engine="pdflatex", domain="math_grid",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{amsmath,amssymb,mathtools}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Grids and cases}" + "\n"
            r"Inline small matrix $\begin{smallmatrix} 1 & 2 \\ 3 & 4 \end{smallmatrix}$ inside prose." + "\n"
            r"\[ M = \begin{array}{ccl} a_{11} & a_{12} & \text{first row} \\ b_{1} & b_{2} & \text{second row} \end{array} \]" + "\n"
            r"\[ N = \begin{pmatrix} \begin{pmatrix} a & b \\ c & d \end{pmatrix} & I_{2} \\ 0 & E \end{pmatrix} \]" + "\n"
            r"\[ f(x) = \begin{cases} x^{2}, & x\geq 0, \\ -x, & x<0, \end{cases} \qquad "
            r"\begin{aligned} u &= v + w \\ &= z \end{aligned} \]" + "\n"
            r"Binomial $\binom{n}{k}$ and substack $\sum_{\substack{i,j<n\\ i\neq j}} a_{ij}$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("array", "nested_matrix", "cases", "aligned"),
    ),
    Template(
        id="palatino_newpx", title="Palatino / newpx text and math fonts",
        engine="pdflatex", domain="font_noncm",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{newpxtext}" + "\n" + r"\usepackage{newpxmath}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Palatino test}" + "\n"
            r"Text in newpx: \textbf{bold word}, \textit{italic word}, \textsc{Small Caps} and ordinary prose." + "\n"
            r"\[ \int_{0}^{\pi} \sin x\,dx = 2, \qquad \frac{\partial f}{\partial x} = \lambda x^{2}. \]" + "\n"
            r"Inline $\alpha+\beta\leq\gamma$ and $\mathcal{F}(x)$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("newpxmath", "palatino", "math_alphabet"),
    ),
    Template(
        id="libertine_font", title="Linux Libertine text and Libertine math",
        engine="pdflatex", domain="font_noncm",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{libertine}" + "\n" + r"\usepackage{libertinust1math}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Libertine specimen}" + "\n"
            r"Office affinity flushes flags. \textbf{Strong claim} and \emph{gentle emphasis} appear here." + "\n"
            r"Inline math $f(z)=\frac{1}{2\pi i}\oint_{\gamma} \frac{g(\zeta)}{\zeta-z}\,d\zeta$ and $\mathbf{v}$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("libertine", "ligature", "math"),
    ),
    Template(
        id="newtx_font", title="NewTX Times-like text and math",
        engine="pdflatex", domain="font_noncm",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{newtxtext,newtxmath}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Times specimen}" + "\n"
            r"Office affinity flushes flags. \textbf{Strong claim} and \textit{gentle emphasis} appear here." + "\n"
            r"Inline math $x^{2}+y^{2}=z^{2}$ and $\sqrt{2}\approx 1.414$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("newtx", "times", "ligature"),
    ),
    Template(
        id="xelatex_math_alphabets", title="XeLaTeX unicode-math alphabets and Greek",
        engine="xelatex", domain="font_unicode_math",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{amsmath}" + "\n" + r"\usepackage{unicode-math}" + "\n"
            r"\setmathfont{Latin Modern Math}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Mathematical alphabets}" + "\n"
            r"Inline alphabets: $\symbb{R}$, $\symcal{F}$, $\symfrak{g}$, $\symbf{v}$, $\symrm{sin} x$, "
            r"$\symit{u}$, $\symsf{s}$, $\symtt{t}$, $\mathbb{Z}$ and $\mathcal{L}$." + "\n"
            r"Greek: $\alpha+\beta=\Gamma$, $\symup{\alpha}+\alpha$, $\boldsymbol{\pi}$." + "\n"
            r"\[ \symcal{L}[f](s) = \int_{0}^{\infty} f(t) e^{-st}\,dt. \]" + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("unicode-math", "alphabets", "greek"),
    ),
    Template(
        id="lualatex_unicode", title="LuaLaTeX with fontspec and unicode-math",
        engine="lualatex", domain="font_unicode_math",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{fontspec}" + "\n" + r"\usepackage{unicode-math}" + "\n"
            r"\setmathfont{Latin Modern Math}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{LuaTeX specimen}" + "\n"
            r"LuaTeX body text with \textbf{bold} and \emph{emphasis}. Math $a^{2}+b^{2}=c^{2}$ and "
            r"$\mathfrak{h}$ with $\mathbb{C}$." + "\n"
            r"\[ \prod_{i=1}^{m} (1-x_{i}) = \sum_{k=0}^{m} (-1)^{k} e_{k}(x). \]" + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("lualatex", "unicode-math"),
    ),
    Template(
        id="cjk_styles", title="Chinese ctex with SimSun body, SimHei bold, KaiTi italic",
        engine="xelatex", domain="cjk",
        tex=(
            r"\documentclass[UTF8,fontset=none,12pt]{ctexart}" + "\n" + GEOMETRY + "\n"
            r"\setCJKmainfont[BoldFont={SimHei},ItalicFont={KaiTi}]{SimSun}" + "\n"
            r"\setCJKsansfont{SimHei}" + "\n"
            r"\setCJKmonofont{FangSong}" + "\n"
            r"\usepackage{amsmath,amssymb}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{基本定义}" + "\n"
            r"这是一段普通宋体正文，包含数学公式 $a^{2}+b^{2}=c^{2}$ 和行内变量 $x$。" + "\n"
            r"\textbf{重点结论：连续性}是微积分的基础概念，黑体字用于强调定理标签。" + "\n"
            r"\textit{楷体注记：此处使用楷体字形表示补充说明}，与正常宋体有所区别。" + "\n"
            r"\[ \lim_{n\to\infty} \left(1+\frac{1}{n}\right)^{n} = e. \]" + "\n"
            r"\begin{itemize}\item 第一项说明。\item 第二项含 \textbf{加粗关键词} 与普通文字对比。\end{itemize}" + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("ctex", "SimSun", "SimHei", "KaiTi"),
    ),
    Template(
        id="ligature_prose", title="Ligatures, dashes, quotes and small caps",
        engine="pdflatex", domain="typography",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage[T1]{fontenc}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Typographic features}" + "\n"
            r"Office affinity differs from fluff flags; fine flies flow efficiently." + "\n"
            r"Dashes: ranges 10--20 and a sentence --- with em dash --- here. Quotes ``like this'' and `single'." + "\n"
            r"Small caps: \textsc{Small Caps Heading}. Also \textbf{Office Affinity} in bold and \textit{Fluff Flags} in italic." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("ligature", "dash", "smallcaps"),
    ),
    Template(
        id="prose_hyphenation", title="Long-word English prose sensitive to hyphenation on reflow",
        engine="pdflatex", domain="prose_reflow",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\begin{document}" + "\n"
            r"\section{Approximation and representation}" + "\n"
            r"The characterization and internationalization of mathematical representations require "
            r"systematic approximation and decomposition of complicated expressions. Characteristic "
            r"decompositions of noncommutative transformations provide representations that are "
            r"independent of the particular parametrization chosen for the original configuration." + "\n"
            r"In practice, typographical hyphenation changes whenever line breaking is recomputed, "
            r"although the underlying sequence of letters and words remains completely unchanged." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("prose", "hyphenation", "reflow"),
    ),
    Template(
        id="tables_rules", title="booktabs and ruled tables plus fraction bars",
        engine="pdflatex", domain="table_rule",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{booktabs,amsmath}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Tables and rules}" + "\n"
            r"\begin{center}\begin{tabular}{|c|c|}\hline $x$ & $y$ \\ \hline 1 & 2 \\ \hline 3 & 4 \\ \hline \end{tabular}\end{center}" + "\n"
            r"\begin{center}\begin{tabular}{ccc}\toprule Name & Value & Ratio \\ \midrule Alpha & $\frac{1}{2}$ & $\frac{3}{4}$ \\ Beta & $\frac{2}{3}$ & $\frac{5}{6}$ \\ \bottomrule \end{tabular}\end{center}" + "\n"
            r"Inline fraction $\frac{a}{b}$ next to $\frac{c}{d}$ and $\frac{e}{f}$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("booktabs", "table", "rules", "fraction"),
    ),
    Template(
        id="graphics_objects", title="Four raster images and TikZ vector shapes without text labels",
        engine="pdflatex", domain="graphics",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{graphicx,tikz}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Figures}" + "\n"
            r"\noindent\includegraphics[width=36pt]{img_red.png}\par" + "\n"
            r"\noindent\includegraphics[width=36pt]{img_blue.png}\par" + "\n"
            r"\noindent\includegraphics[width=36pt]{img_green.png}\par" + "\n"
            r"\noindent\includegraphics[width=36pt]{img_gold.png}\par" + "\n"
            r"\begin{center}\begin{tikzpicture}[scale=0.8]" + "\n"
            r"\fill[blue] (0,0) circle (5pt);" + "\n"
            r"\fill[red] (1,0) circle (5pt);" + "\n"
            r"\fill[green] (2,0) circle (5pt);" + "\n"
            r"\fill[orange] (3,0) circle (5pt);" + "\n"
            r"\fill[black] (4,0) circle (5pt);" + "\n"
            r"\draw[->] (0,0) .. controls (1,1) and (2,-1) .. (4,0);" + "\n"
            r"\end{tikzpicture}\end{center}" + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("image", "tikz", "vector", "raster"),
    ),
    Template(
        id="twocolumn_layout", title="Two-column article layout (scope stress)",
        engine="pdflatex", domain="multicolumn",
        tex=(
            r"\documentclass[11pt,twocolumn]{article}" + "\n"
            r"\usepackage[a4paper,textwidth=165mm,columnsep=8mm,top=22mm]{geometry}" + "\n"
            r"\usepackage{amsmath}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Left to right columns}" + "\n"
            r"The first column contains ordinary discussion of algebraic identities and their analytic consequences. "
            r"Formulas such as $x^{2}+1$ and $\frac{a}{b}$ should remain readable in the reconstructed order." + "\n"
            r"\[ \int_{a}^{b} f(x)\,dx = F(b)-F(a). \]" + "\n"
            r"\section{Second heading}" + "\n"
            r"Additional prose continues into the second column where independent lines have similar baselines "
            r"to lines in the first column. Correct reading order follows one column before starting the next." + "\n"
            r"\[ \sum_{k=1}^{n} k^{2} = \frac{n(n+1)(2n+1)}{6}. \]" + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("twocolumn", "scope_stress"),
    ),
    Template(
        id="hyperref_footnotes", title="Hyperlinks, footnotes, theorem environments",
        engine="pdflatex", domain="links_notes",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{amsthm}" + "\n" + r"\usepackage[colorlinks=true,linkcolor=blue]{hyperref}" + "\n"
            r"\newtheorem{lemma}{Lemma}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Notes and references}" + "\n"
            r"See Section~\ref{sec:notes} and \href{https://example.org/docs}{the documentation link}. "
            r"A statement with a footnote\footnote{First footnote text explaining notation.} and another one\footnote{Second footnote details.}." + "\n"
            r"\begin{lemma}If $p$ is prime then $p$ divides $ab$ implies $p\mid a$ or $p\mid b$.\end{lemma}" + "\n"
            r"\section{Further notes}\label{sec:notes}" + "\n"
            r"Additional paragraph with another external \href{https://example.com}{reference hyperlink} and math $\frac{x}{y}\mid z$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("hyperref", "footnote", "theorem", "mid"),
    ),
    Template(
        id="theorems_lists_styles", title="Theorem-like environments, lists and small caps",
        engine="pdflatex", domain="style_structure",
        tex=(
            r"\documentclass[11pt]{article}" + "\n" + GEOMETRY + "\n"
            r"\usepackage{amsmath,amssymb,amsthm,enumitem}" + "\n"
            r"\newtheorem{definition}{Definition}" + "\n"
            r"\newtheorem{proposition}{Proposition}" + "\n"
            r"\begin{document}" + "\n"
            r"\section{Structural blocks}" + "\n"
            r"\begin{definition}[Continuity]A map $f:X\to Y$ is continuous if preimages of open sets are open.\end{definition}" + "\n"
            r"\begin{proposition}Every linear map is continuous.\end{proposition}" + "\n"
            r"\begin{enumerate}[label=(\roman*)]\item First enumerated statement with \textbf{bold phrase}.\item Second item with \emph{emphasized phrase} and $\mathbf{w}$.\end{enumerate}" + "\n"
            r"\begin{itemize}\item Bullet one.\item Bullet two with $\mathfrak{g}$ and $\mathcal{C}$.\end{itemize}" + "\n"
            r"\textsc{Small Caps Lead-in} followed by ordinary text and $\mathsf{s}$ plus $\mathtt{m}$." + "\n"
            r"\end{document}" + "\n"
        ),
        tags=("theorem", "enumitem", "mathfont", "smallcaps"),
    ),
    Template(
        id="dense_multipage", title="Dense 10+ page document with running headers (>8000 tokens)",
        engine="pdflatex", domain="large_dense",
        tex=_dense_multipage_tex(),
        tags=("dense", "multipage", "running_header", "autojunk"),
    ),
]

TEMPLATES_BY_ID: dict[str, Template] = {t.id: t for t in TEMPLATES}


# ---------------------------------------------------------------------------
# Metamorphic relations: same underlying content should survive specific changes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MetamorphicSpec:
    id: str
    category: str
    template_id: str
    description: str
    # transform returns new TeX or None if the template lacks the anchor
    transform: Callable[[str], Optional[str]]
    mode: str = "h1"             # "h1" (expect H1) or "content_style" (expect content & style pass)
    use_ref_tex: bool = False    # also pass tex_path/ref_tex_path for AST formula comparison
    profile: str = "ai_read"


def _replace_once(tex: str, old: str, new: str) -> Optional[str]:
    if old not in tex:
        return None
    return tex.replace(old, new, 1)


METAMORPHICS: list[MetamorphicSpec] = [
    MetamorphicSpec(
        id="paginate_newpage", category="pagination_reflow", template_id="cm_macro_alg",
        description="在后续小节强制分页（页数改变、正文内容与行距不变）",
        transform=lambda t: _replace_once(t, r"\subsection{Remarks}", r"\newpage\subsection{Remarks}"),
        mode="h1",
    ),
    MetamorphicSpec(
        id="paginate_taller_page", category="pagination_reflow", template_id="prose_hyphenation",
        description="增加纸面高度使分页变化（正文与版心宽度不变）",
        transform=lambda t: _replace_once(t, "textheight=205mm", "textheight=260mm"),
        mode="content_style",
    ),
    MetamorphicSpec(
        id="delim_dollar_to_paren_pdf", category="math_delim_syntax", template_id="cm_macro_alg",
        description="行内 $...$ 改为 \\(...\\)（PDF-only 应不变）",
        transform=lambda t: t.replace(r"$x^{2}$", r"\(x^{2}\)").replace("$x,y", r"\(x,y"),
        mode="h1",
    ),
    MetamorphicSpec(
        id="delim_dollar_to_paren_ast", category="math_delim_syntax_ast", template_id="cm_macro_alg",
        description="行内 $...$ 改为 \\(...\\)，带 --ref-tex 比较公式 AST",
        transform=lambda t: t.replace(r"$x^{2}$", r"\(x^{2}\)"),
        mode="h1", use_ref_tex=True,
    ),
    MetamorphicSpec(
        id="macro_to_inline_pdf", category="macro_vs_inline", template_id="cm_macro_alg",
        description="自定义宏 \\R 展开为 \\mathbb{R}（PDF 内容不变）",
        transform=lambda t: t.replace(r"$x,y\in\R^{n}$", r"$x,y\in\mathbb{R}^{n}$"),
        mode="h1",
    ),
    MetamorphicSpec(
        id="macro_to_inline_ast", category="macro_vs_inline_ast", template_id="cm_macro_alg",
        description="自定义宏 \\R 展开为 \\mathbb{R}，带 --ref-tex 比较公式 AST",
        transform=lambda t: t.replace(r"$x,y\in\R^{n}$", r"$x,y\in\mathbb{R}^{n}$"),
        mode="h1", use_ref_tex=True,
    ),
    MetamorphicSpec(
        id="left_right_equiv_parens", category="delimiter_sizing_ast", template_id="amsmath_grids",
        description=r"f(x) 与 f\left(x\right)（相同小括号字形）比较公式 AST",
        transform=lambda t: _replace_once(t, "f(x)", r"f\left(x\right)"),
        mode="h1", use_ref_tex=True,
    ),
    MetamorphicSpec(
        id="disable_ligatures", category="ligature_representation", template_id="ligature_prose",
        description="用 microtype 禁用连字：ﬁ 连字字形拆成 f+i 独立字形",
        transform=lambda t: _replace_once(t, r"\usepackage[T1]{fontenc}", r"\usepackage[T1]{fontenc}" + "\n" + r"\usepackage{microtype}" + "\n" + r"\DisableLigatures{encoding = * , family = * }"),
        mode="content_style",
    ),
    MetamorphicSpec(
        id="swap_cm_to_lmodern", category="font_family_serif_swap", template_id="cm_macro_alg",
        description="CM 文本字体换成 Latin Modern（同类衬线，粗斜体不变）",
        transform=lambda t: _replace_once(t, r"\documentclass[11pt]{article}", r"\documentclass[11pt]{article}" + "\n" + r"\usepackage{lmodern}"),
        mode="content_style",
    ),
    MetamorphicSpec(
        id="textwidth_narrower_prose", category="textwidth_hyphenation_reflow", template_id="prose_hyphenation",
        description="略缩文本宽度触发重新断词/连字符位置变化（换行允许变化）",
        transform=lambda t: _replace_once(t, "textwidth=118mm", "textwidth=105mm"),
        mode="content_style",
    ),
    MetamorphicSpec(
        id="cjk_heading_macro_equiv", category="macro_vs_inline", template_id="cjk_styles",
        description="中文 \\textbf 包装替换为显式加粗字体声明（视觉同为黑体加粗）",
        transform=lambda t: _replace_once(t, r"\textbf{重点结论：连续性}", r"{\bfseries 重点结论：连续性}"),
        mode="content_style",
    ),
]


# ---------------------------------------------------------------------------
# Fault mutations: unambiguous semantic/visual defects that must NOT get H1
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class FaultSpec:
    id: str
    category: str
    template_id: str
    description: str
    transform: Callable[[str], Optional[str]]
    expected_soft_bins: tuple[str, ...] = ()
    profile: str = "ai_read"
    severity_group: str = "core"  # "core" 计入主漏检率； "subtle" 单列语义细微探测


FAULTS: list[FaultSpec] = [
    FaultSpec(
        id="inline_sup_end_to_sub", category="sup_to_sub", template_id="cm_macro_alg",
        description="独立行尾上标 $b^{2}$ 改为 $b_{2}$（字符集相同、字号相同，仅上下位置变）",
        transform=lambda t: _replace_once(t, "$b^{2}$", "$b_{2}$"),
        expected_soft_bins=("B43",), severity_group="subtle",
    ),
    FaultSpec(
        id="exponent_flatten_to_base", category="script_flatten", template_id="cm_macro_alg",
        description="$x^{2}$ 改成 $x{2}$（上标平铺为正文大小普通字符）",
        transform=lambda t: _replace_once(t, "$x^{2}$", "$x{2}$"),
        expected_soft_bins=("B43", "B47", "B21", "B41", "B42"),
    ),
    FaultSpec(
        id="flip_inequality", category="symbol_substitution", template_id="cm_macro_alg",
        description="不等式方向反转 \\leq → \\geq",
        transform=lambda t: _replace_once(t, r"\leq", r"\geq"),
        expected_soft_bins=("B40", "B41", "B42"),
    ),
    FaultSpec(
        id="drop_token_qw37", category="token_deletion", template_id="cm_macro_alg",
        description="删除代码串 QW37 中的一个字符 3",
        transform=lambda t: _replace_once(t, r"\mathrm{QW37}", r"\mathrm{QW7}"),
        expected_soft_bins=("B41",),
    ),
    FaultSpec(
        id="swap_math_letters", category="token_substitution", template_id="cm_macro_alg",
        description="分式分子字母替换 p → z",
        transform=lambda t: _replace_once(t, r"\frac{p}{q}", r"\frac{z}{q}"),
        expected_soft_bins=("B40", "B41"),
    ),
    FaultSpec(
        id="frac_bar_removed_genfrac", category="fraction_bar_removed", template_id="tables_rules",
        description="把 $\\frac{a}{b}$ 改为 0 厚度的 \\genfrac（保留 a,b 但去掉分数线规则）",
        transform=lambda t: _replace_once(t, r"\frac{a}{b}", r"\genfrac{}{}{0pt}{0}{a}{b}"),
        expected_soft_bins=("B45", "B44"), severity_group="core",
    ),
    FaultSpec(
        id="drop_half_fraction_bars", category="many_fraction_bars_removed", template_id="tables_rules",
        description="删去文中 3 个内联分式中的分数线结构（总数容差可能掩盖）",
        transform=lambda t: t.replace(r"\frac{c}{d}", r"\genfrac{}{}{0pt}{0}{c}{d}").replace(r"\frac{e}{f}", r"\genfrac{}{}{0pt}{0}{e}{f}"),
        expected_soft_bins=("B45", "B44"),
    ),
    FaultSpec(
        id="bold_prose_removed", category="bold_lost", template_id="cm_macro_alg",
        description="显式粗体词 \\textbf{Bold term} 取消粗体",
        transform=lambda t: _replace_once(t, r"\textbf{Bold term}", "Bold term"),
        expected_soft_bins=("B47",),
    ),
    FaultSpec(
        id="italic_prose_removed", category="italic_lost", template_id="cm_macro_alg",
        description="斜体词 \\textit{italic term} 取消斜体",
        transform=lambda t: _replace_once(t, r"\textit{italic term}", "italic term"),
        expected_soft_bins=("B47",),
    ),
    FaultSpec(
        id="cjk_simhei_bold_to_simsun", category="cjk_bold_lost", template_id="cjk_styles",
        description="中文加粗 \\textbf{重点结论：连续性}（SimHei 黑体）改为普通 SimSun 宋体",
        transform=lambda t: _replace_once(t, r"\textbf{重点结论：连续性}", "重点结论：连续性"),
        expected_soft_bins=("B47",),
    ),
    FaultSpec(
        id="mathcal_style_to_plain", category="math_alphabet_style_lost", template_id="cm_macro_alg",
        description=r"花体 \mathcal{A} 改成普通 {A}（测试花体样式是否被字族折叠漏掉）",
        transform=lambda t: _replace_once(t, r"\mathcal{A}", "{A}"),
        expected_soft_bins=("B47",), severity_group="subtle",
    ),
    FaultSpec(
        id="math_blackboard_to_plain", category="math_alphabet_style_lost", template_id="cm_macro_alg",
        description=r"正文中的黑板粗体 \mathbb{R} 改成普通 {R}（仅单处，不动宏定义）",
        transform=lambda t: _replace_once(t, r"\mathbb{R}\setminus", r"{R}\setminus"),
        expected_soft_bins=("B47",), severity_group="core",
    ),
    FaultSpec(
        id="swap_adjacent_items", category="reading_order_swap", template_id="theorems_lists_styles",
        description="交换两个连续列表项顺序（内容多重集完全不变）",
        transform=lambda t: _replace_once(t, r"\item First enumerated statement with \textbf{bold phrase}.\item Second item with \emph{emphasized phrase} and $\mathbf{w}$.", r"\item Second item with \emph{emphasized phrase} and $\mathbf{w}$.\item First enumerated statement with \textbf{bold phrase}."),
        expected_soft_bins=("B42",),
    ),
    FaultSpec(
        id="swap_sentence_order", category="reading_order_swap", template_id="prose_hyphenation",
        description="交换两段独立句子的先后顺序（字符多重集不变）",
        transform=lambda t: _swap_paragraphs(t),
        expected_soft_bins=("B42",),
    ),
    FaultSpec(
        id="drop_1_of_4_images", category="partial_image_loss", template_id="graphics_objects",
        description="4 张内嵌图片中删掉第 2 张（零文字变化，纯对象丢失）",
        transform=lambda t: _replace_once(t, r"\noindent\includegraphics[width=36pt]{img_blue.png}\par" + "\n", ""),
        expected_soft_bins=("B45",),
    ),
    FaultSpec(
        id="drop_1_image_of_2_scaled", category="image_area_loss", template_id="graphics_objects",
        description="删掉 4 张图片中的 1 张并观察对象容差漏检率",
        transform=lambda t: _replace_once(t, r"\noindent\includegraphics[width=36pt]{img_green.png}\par" + "\n", ""),
        expected_soft_bins=("B45",),
    ),
    FaultSpec(
        id="swap_image_content_same_size", category="image_content_swap", template_id="graphics_objects",
        description="把红色图片引用换成蓝色图片（尺寸与位置完全不变，纯内容替换）",
        transform=lambda t: _replace_once(t, r"\includegraphics[width=36pt]{img_red.png}", r"\includegraphics[width=36pt]{img_blue.png}"),
        expected_soft_bins=("B45",),
    ),
    FaultSpec(
        id="drop_1_of_5_tikz_fills", category="vector_path_loss", template_id="graphics_objects",
        description="删除 TikZ 5 个填充圆中的 1 个（填充矢量路径计数下降 1）",
        transform=lambda t: _replace_once(t, r"\fill[red] (1,0) circle (5pt);" + "\n", ""),
        expected_soft_bins=("B45",),
    ),
    FaultSpec(
        id="remove_hyperlink_annotation", category="link_annotation_loss", template_id="hyperref_footnotes",
        description="把一个 \\href 外链改成普通文本（文字不变但链接注解丢失）",
        transform=lambda t: _replace_once(t, r"\href{https://example.com}{reference hyperlink}", "reference hyperlink"),
        expected_soft_bins=("B45",), severity_group="subtle",
    ),
    FaultSpec(
        id="dense_single_char_edit", category="large_stream_localization", template_id="dense_multipage",
        description="超过 8000 token 的多页文档中把 QW37 改为 QW38（只改 1 个字符）",
        transform=lambda t: _replace_once(t, r"\mathrm{QW37}", r"\mathrm{QW38}"),
        expected_soft_bins=("B40", "B41", "B42"),
    ),
]


def _swap_paragraphs(t: str) -> Optional[str]:
    p1 = (
        "The characterization and internationalization of mathematical representations require "
        "systematic approximation and decomposition of complicated expressions."
    )
    p2 = (
        "In practice, typographical hyphenation changes whenever line breaking is recomputed, "
        "although the underlying sequence of letters and words remains completely unchanged."
    )
    # Swap two full paragraph strings while leaving line-break spaces identical.
    if p1 not in t or p2 not in t:
        return None
    mid = "SWAP_SENTINEL_NEVER_PRESENT"
    t2 = t.replace(p1, mid, 1).replace(p2, p1, 1).replace(mid, p2, 1)
    return t2


# Ordered mapping for quick lookup by category in tests/reports.
FAULTS_BY_CATEGORY: dict[str, list[FaultSpec]] = {}
for _f in FAULTS:
    FAULTS_BY_CATEGORY.setdefault(_f.category, []).append(_f)
