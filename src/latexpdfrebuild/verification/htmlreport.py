"""Self-contained HTML reports with ATE bins and page defect maps."""

from __future__ import annotations

import base64
import html
import json
from pathlib import Path
from typing import Any

import pymupdf as fitz


_CSS = """
body{font-family:system-ui,-apple-system,'Segoe UI',sans-serif;margin:24px;color:#1f2328;background:#fff;line-height:1.5}
h1{font-size:22px;margin:0 0 8px}h2{font-size:17px;margin-top:24px;border-bottom:1px solid #d0d7de;padding-bottom:4px}
.cards{display:flex;flex-wrap:wrap;gap:12px;margin:12px 0}.card{border:1px solid #d0d7de;border-radius:8px;padding:12px 16px;min-width:150px}
.k{font-size:12px;color:#57606a}.v{font-size:20px;font-weight:600}.small{font-size:12px;color:#57606a}
.badge{display:inline-block;padding:2px 8px;border-radius:6px;font-weight:600;font-size:13px;margin:2px}
.H1{background:#dafbe1;color:#1a7f37}.H2{background:#fff8c5;color:#7d4e00}.H3{background:#ddf4ff;color:#0969da}.H4{background:#ffebe9;color:#cf222e}.H5{background:#f6f8fa;color:#57606a}
table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}th,td{border:1px solid #d0d7de;padding:6px 8px;text-align:left;vertical-align:top}th{background:#f6f8fa}
.bar{height:10px;background:#eff2f5;border-radius:5px;overflow:hidden}.fill{height:10px;background:#0969da}
.map{position:relative;display:inline-block;border:1px solid #d0d7de;margin:8px;max-width:100%}.map img{display:block;width:560px;height:auto}
.box{position:absolute;border:2px solid rgba(207,34,46,.9);background:rgba(207,34,46,.15)}
.box.style{border-color:rgba(9,105,218,.9);background:rgba(9,105,218,.12)}
.box.spatial{border-color:rgba(124,58,237,.95);background:rgba(124,58,237,.14)}
pre{background:#f6f8fa;padding:10px;border-radius:6px;overflow:auto;font-size:12px}
details{margin:8px 0}summary{cursor:pointer;font-weight:600}
"""


def _esc(s: Any) -> str:
    return html.escape("" if s is None else str(s))


def _badge(hard_bin: str, label: str) -> str:
    return f'<span class="badge {_esc(hard_bin)}">{_esc(label)}</span>'


def _page_png_b64(pdf_path: str, page_num: int, scale: float = 1.0) -> str | None:
    try:
        with fitz.open(pdf_path) as doc:
            if page_num < 1 or page_num > doc.page_count:
                return None
            pix = doc[page_num - 1].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            return base64.b64encode(pix.tobytes("png")).decode("ascii")
    except Exception:
        return None


def _page_size(pdf_path: str) -> dict[int, tuple[float, float]]:
    out: dict[int, tuple[float, float]] = {}
    try:
        with fitz.open(pdf_path) as doc:
            for i, page in enumerate(doc, 1):
                out[i] = (float(page.rect.width), float(page.rect.height))
    except Exception:
        pass
    return out


def _defect_overlays(report: dict[str, Any]) -> tuple[dict[int, list[tuple[dict[str, Any], str]]], dict[int, list[tuple[dict[str, Any], str]]]]:
    """Collect (bbox, css_class) overlays for original and rebuilt PDFs."""
    o_pts: dict[int, list[tuple[dict[str, Any], str]]] = {}
    r_pts: dict[int, list[tuple[dict[str, Any], str]]] = {}

    def put(target, page, bbox, cls):
        if bbox and page:
            target.setdefault(int(page), []).append((bbox, cls))

    content = report.get("content", {})
    for m in content.get("missing", []):
        b = m.get("original", {}).get("bbox")
        put(o_pts, m.get("page"), b, "box")
    for s in content.get("substitutions", []):
        put(o_pts, s.get("page"), s.get("original", {}).get("bbox"), "box")
        put(r_pts, s.get("rebuilt_page"), s.get("rebuilt", {}).get("bbox"), "box")
    for e in content.get("extra", []):
        put(r_pts, e.get("page"), e.get("rebuilt", {}).get("bbox"), "box")
    for s in report.get("spatial", {}).get("examples", []):
        put(o_pts, s.get("page"), s.get("original", {}).get("bbox"), "box spatial")
    for st in report.get("style", {}).get("examples", []):
        put(o_pts, st.get("page"), st.get("original", {}).get("bbox"), "box style")
    return o_pts, r_pts


def render_report_html(report: dict[str, Any], *, max_map_pages: int = 20) -> str:
    b = report.get("binning", {})
    s = report.get("summary", {})
    sc = report.get("scores", {})
    hb = b.get("hard_bin", "H5")
    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'><title>Verifier v2 Report</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>Verifier v2 · {_esc(Path(str(report.get('original', {}).get('path', ''))).name)}</h1>",
        _badge(hb, b.get("label", hb)),
        f"<span class='small'>profile={_esc(report.get('profile'))} · schema={_esc(report.get('schema'))} · disposition={_esc(b.get('disposition'))}</span>",
        "<div class='cards'>",
        f"<div class='card'><div class='k'>主分 Bin</div><div class='v'>{_esc(b.get('soft_bin'))}</div><div class='small'>{_esc(b.get('title'))}</div></div>",
        f"<div class='card'><div class='k'>综合分</div><div class='v'>{_esc(sc.get('composite'))}</div><div class='small'>硬门禁: {'PASS' if s.get('hard_gates_passed') else 'FAIL'}</div></div>",
        f"<div class='card'><div class='k'>交付判定</div><div class='v'>{_esc(s.get('verdict'))}</div><div class='small'>{_esc(s.get('disposition'))}</div></div>",
        f"<div class='card'><div class='k'>可重测 / 建议动作</div><div class='small' style='font-size:13px'>{'retestable: 是' if b.get('retestable') else 'retestable: 否'}<br>{_esc(b.get('action'))}</div></div>",
        "</div>",
    ]

    # Secondary bins and not-run items.
    if b.get("secondary_bins"):
        parts.append("<p><b>次级命中软 bin：</b>" + " ".join(_badge(x["hard_bin"], f"{x['code']} {x['title']}") for x in b["secondary_bins"]) + "</p>")
    if b.get("not_run"):
        parts.append(f"<p class='small'><b>未执行项（not_run）：</b>{_esc(', '.join(b['not_run']))}（未执行不等于通过）</p>")

    # Retest block.
    rt = report.get("retest") or {}
    if rt.get("triggered"):
        parts.append(
            f"<h2>重测轨迹（Retest）</h2><p>首次：{_esc(rt['first_pass']['label'])} → 最终：{_esc(rt['final_pass']['label'])} · "
            f"通过改善：{_esc(rt.get('improved_pass'))}</p>"
            f"<details><summary>修复详情</summary><pre>{_esc(json.dumps(rt.get('repair'), ensure_ascii=False, indent=2))}</pre></details>"
        )

    # Score table.
    parts.append("<h2>连续分数（0–100）</h2><table><tr><th>维度</th><th>分数</th><th>占比图</th></tr>")
    for k, v in sc.get("components", {}).items():
        if v is None:
            parts.append(f"<tr><td>{_esc(k)}</td><td>—</td><td class='small'>not_run</td></tr>")
        else:
            parts.append(f"<tr><td>{_esc(k)}</td><td>{_esc(v)}</td><td><div class='bar'><div class='fill' style='width:{max(0, min(100, float(v))):.1f}%'></div></div></td></tr>")
    parts.append("</table>")

    # Defect maps (wafer-map analogue).
    o_pts, r_pts = _defect_overlays(report)
    o_pdf = str(report.get("original", {}).get("path", ""))
    r_pdf = str(report.get("rebuilt", {}).get("path") or "")
    parts.append("<h2>文档缺陷地图（Page Defect Map）</h2>")
    parts.append("<p class='small'>红=正文缺失/替换（原 PDF），橙框外推的重建页位置在重建图标注，紫=上下标/脚本空间归属异常，蓝=样式类别异常。只显示有缺陷示例的页（最多 " + str(max_map_pages) + " 页）。</p>")
    parts.append("<p class='small'>图例：<span class='box' style='position:static;display:inline-block;width:14px;height:10px'></span> 内容缺陷　"
                 "<span class='box spatial' style='position:static;display:inline-block;width:14px;height:10px'></span> 公式脚本归属　"
                 "<span class='box style' style='position:static;display:inline-block;width:14px;height:10px'></span> 样式类别</p>")
    shown = 0
    for title, pdf_path, pts in (("原 PDF", o_pdf, o_pts), ("重建 PDF", r_pdf, r_pts)):
        if not pts or not pdf_path or not Path(pdf_path).exists():
            continue
        sizes = _page_size(pdf_path)
        for pg in sorted(pts):
            if shown >= max_map_pages:
                break
            w, h = sizes.get(pg, (612.0, 792.0))
            b64 = _page_png_b64(pdf_path, pg)
            if not b64:
                continue
            shown += 1
            parts.append(f"<div><h3 style='font-size:14px'>{_esc(title)} · 第 {_esc(pg)} 页（{len(pts[pg])} 处标注）</h3><div class='map'><img src='data:image/png;base64,{b64}' alt='page {pg}'/>")
            for bbox, cls in pts[pg][:300]:
                x0, y0, x1, y1 = bbox
                left = max(0.0, x0 / w * 100.0)
                top = max(0.0, y0 / h * 100.0)
                width = max(0.5, (x1 - x0) / w * 100.0)
                height = max(0.5, (y1 - y0) / h * 100.0)
                parts.append(f'<div class="{cls}" style="left:{left:.2f}%;top:{top:.2f}%;width:{width:.2f}%;height:{height:.2f}%"></div>')
            parts.append("</div></div>")
    if shown == 0:
        parts.append("<p class='small'>当前报告没有可绘制的 bbox 缺陷标注（可能是 H5/编译失败/not_run 或纯通过结果）。</p>")

    # Key details tables.
    c = report.get("content", {})
    parts.append("<h2>内容 / 公式 / 对象摘要</h2><table>")
    rows = [
        ("内容 token 数（原→重建）", f"{c.get('original_tokens')} → {c.get('rebuilt_tokens')}"),
        ("缺失 / 多余 / 替换", f"{c.get('missing_count')} / {c.get('extra_count')} / {c.get('substitution_count')}"),
        ("公式脚本空间失配", str(report.get("spatial", {}).get("mismatch_count"))),
        ("样式失配数", str(report.get("style", {}).get("mismatch_count"))),
        ("对象通过", str(report.get("objects", {}).get("passed"))),
        ("编译状态", str((report.get("compile") or {}).get("compiled")) if report.get("compile") else "未触发编译"),
    ]
    for k, v in rows:
        parts.append(f"<tr><th>{_esc(k)}</th><td>{_esc(v)}</td></tr>")
    parts.append("</table>")

    for key in ("content", "style", "spatial", "formula", "objects", "layout_style", "artifacts", "compile"):
        val = report.get(key)
        if val is None:
            continue
        parts.append(f"<details><summary>详细数据：{_esc(key)}</summary><pre>{_esc(json.dumps(val, ensure_ascii=False, indent=2)[:60000])}</pre></details>")
    parts.append("</body></html>")
    return "".join(parts)


def write_report_html(report: dict[str, Any], path: str | Path, **kwargs: Any) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_report_html(report, **kwargs), encoding="utf-8")
    return str(p.resolve())


def render_batch_html(batch: dict[str, Any]) -> str:
    s = batch.get("summary", {})
    parts: list[str] = [
        "<!doctype html><html><head><meta charset='utf-8'><title>Verifier v2 Batch</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>Verifier v2 · 批量良率报告</h1><div class='cards'>",
        f"<div class='card'><div class='k'>样本数</div><div class='v'>{_esc(s.get('total'))}</div></div>",
        f"<div class='card'><div class='k'>一次通过率 FPY (H1)</div><div class='v'>{float(s.get('first_pass_yield', 0))*100:.1f}%</div></div>",
        f"<div class='card'><div class='k'>最终良率 Final Yield</div><div class='v'>{float(s.get('final_yield', 0))*100:.1f}%</div></div>",
        f"<div class='card'><div class='k'>均分 / 无效与中止</div><div class='v'>{_esc(s.get('mean_composite_score'))}</div><div class='small'>{_esc(s.get('invalid_or_abort'))} 个 H5</div></div>",
        "</div><h2>软 bin 帕累托（非 H1 主 bin）</h2><table><tr><th>软 bin</th><th>说明</th><th>数量</th><th>占比</th><th>累计占比</th></tr>",
    ]
    for p in s.get("failure_pareto", []):
        parts.append(f"<tr><td>{_esc(p['code'])}</td><td>{_esc(p['title'])}</td><td>{p['count']}</td><td>{p['share']*100:.1f}%</td><td>{p['cumulative_share']*100:.1f}%</td></tr>")
    parts.append("</table><h2>逐份结果</h2><table><tr><th>名称</th><th>分 bin</th><th>硬 bin</th><th>综合分</th><th>首次→最终（重测）</th></tr>")
    for r in batch.get("reports", []):
        b = r.get("binning", {})
        rt = r.get("retest") or {}
        trace = f"{rt['first_pass']['hard_bin']}→{rt['final_pass']['hard_bin']}" if rt.get("triggered") else "—"
        hb = b.get("hard_bin", "H5")
        parts.append(f"<tr><td>{_esc(r.get('item_name'))}</td><td>{_badge(hb, b.get('label', hb))}</td><td>{_esc(hb)}</td><td>{_esc(r.get('scores', {}).get('composite'))}</td><td>{_esc(trace)}</td></tr>")
    parts.append("</table></body></html>")
    return "".join(parts)


def write_batch_html(batch: dict[str, Any], path: str | Path) -> str:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_batch_html(batch), encoding="utf-8")
    return str(p.resolve())
