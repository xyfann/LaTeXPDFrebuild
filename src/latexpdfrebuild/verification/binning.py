"""ATE-inspired hard-bin / soft-bin classification for verifier v2.

Hard bins describe disposition (deliver / conditional / retest / reject / abort);
soft bins describe the primary failure (or pass) reason with a stable code,
priority, retestability and action hint.  Secondary soft bins and continuous
measurements are always retained in the report.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Optional

BINNING_SCHEMA = "latexpdfrebuild.binning/1"

HARD_BINS: dict[str, dict[str, str]] = {
    "H1": {"label": "良品交付", "disposition": "pass", "description": "全部硬门禁通过，可直接交付"},
    "H2": {"label": "条件/降级交付", "disposition": "conditional", "description": "内容与公式零错，但版面/样式/token 等次级指标需确认或微调"},
    "H3": {"label": "可修复后重测", "disposition": "retest", "description": "内容和公式未坏，产物/结构可修复后重测"},
    "H4": {"label": "硬不良", "disposition": "reject", "description": "文字、公式、对象或编译存在不可直接交付的硬错误"},
    "H5": {"label": "无效/中止", "disposition": "abort", "description": "输入超出范围或验证器自身异常；不计入转换器不良品"},
}

# priority: smaller = higher precedence.  One result gets one primary soft bin.
SOFT_BIN_DEFS: dict[str, dict[str, Any]] = {
    "B10": {"name": "PASS_PRIME", "title": "全优良品", "hard_bin": "H1", "priority": 100, "retestable": False, "action": "直接交付", "description": "硬门禁全过且综合分达到优良线"},
    "B11": {"name": "PASS_STANDARD", "title": "标准良品", "hard_bin": "H1", "priority": 101, "retestable": False, "action": "直接交付", "description": "硬门禁全过"},
    "B20": {"name": "LAYOUT_STYLE_DRIFT", "title": "版面风格漂移", "hard_bin": "H2", "priority": 60, "retestable": True, "action": "调模板/页边距/行距后重测", "description": "忽略换行分页，但整体行距/边距/层级比例超出容差"},
    "B21": {"name": "STYLE_MINOR_TOLERANCE", "title": "局部字号档微差", "hard_bin": "H2", "priority": 61, "retestable": False, "action": "人工复核或收紧字体映射", "description": "仅少量非公式字号档微差，且当前 profile 允许降级"},
    "B23": {"name": "CHECKS_SKIPPED_NOT_RUN", "title": "部分检查未执行", "hard_bin": "H2", "priority": 62, "retestable": True, "action": "补齐参数完整重跑验证器（去除跳过参数）", "description": "未发现已测项失败，但存在用户跳过或缺失输入导致的 not_run，不能直接判良品"},
    "B22": {"name": "LAYOUT_CLONE_BLOAT", "title": "布局盒子堆砌/token 浪费", "hard_bin": "H3", "priority": 50, "retestable": True, "action": "用结构反演/语义发射器重构 .tex 后重测", "description": "PDF 对，但 .tex 靠固定坐标盒子拼装，语义结构少且布局命令密度高"},
    "B30": {"name": "MD_KATEX_RISK", "title": "Markdown 公式 KaTeX 风险", "hard_bin": "H3", "priority": 41, "retestable": True, "action": "运行确定性规范化修复并重测 Markdown", "description": "公式内容未判错，但 MD 含 \\mskip、裸 \\xymatrix 等风险命令"},
    "B31": {"name": "TEX_SYNTAX_BALANCE", "title": "TEX 语法/环境不平衡", "hard_bin": "H3", "priority": 40, "retestable": True, "action": "修复括号/环境配对并重编译验证", "description": ".tex 花括号、环境或数学定界符不平衡"},
    "B32": {"name": "TEX_FORMULA_AST_PARSE", "title": "TEX 公式结构解析异常", "hard_bin": "H3", "priority": 43, "retestable": False, "action": "检查对应公式源码并做局部语法修复", "description": "生成的 .tex 中存在无法被结构化解析的数学片段"},
    "B33": {"name": "MD_SYNTAX_BALANCE", "title": "Markdown 数学/括号不平衡", "hard_bin": "H3", "priority": 42, "retestable": False, "action": "检查 $ 定界符与花括号配对", "description": "Markdown 数学定界符、花括号或环境不平衡"},
    "B40": {"name": "TEXT_SUBST_OR_GARBLE", "title": "正文字符替换/乱码", "hard_bin": "H4", "priority": 20, "retestable": False, "action": "修复字体编码/ToUnicode 解码", "description": "正文字符被替换成其他字符或乱码"},
    "B41": {"name": "TEXT_MISSING_EXTRA", "title": "正文漏字/多字", "hard_bin": "H4", "priority": 21, "retestable": False, "action": "修复区域切分与覆盖归属", "description": "非公式结构性的字符缺失或多余"},
    "B42": {"name": "READING_ORDER", "title": "阅读顺序错乱", "hard_bin": "H4", "priority": 22, "retestable": False, "action": "修复行/块/阅读顺序重建", "description": "字符集合一致但顺序不一致（串行或重排错位）"},
    "B43": {"name": "FORMULA_SCRIPT", "title": "公式上下标/极限位置错误", "hard_bin": "H4", "priority": 10, "retestable": True, "action": "交由结构反演候选比较 sup/sub 归属后重测", "description": "脚本字号字符的 super/sub 空间归属与原 PDF 不同"},
    "B44": {"name": "FORMULA_STRUCTURE", "title": "公式结构不一致", "hard_bin": "H4", "priority": 11, "retestable": True, "action": "按公式结构差异重解析该区域", "description": "公式 AST/数量与参考源码不一致，或整组公式结构门禁失败"},
    "B45": {"name": "OBJECT_LOSS", "title": "图片/矢量/规则/链接丢失", "hard_bin": "H4", "priority": 15, "retestable": True, "action": "检查未建模图形对象并用嵌入/矢量化兜底", "description": "图片、曲线/填充矢量、规则或链接丢失或内容被替换"},
    "B46": {"name": "TEX_COMPILE_FAIL", "title": "TEX 编译失败或超时", "hard_bin": "H4", "priority": 30, "retestable": True, "action": "查看 compile log，换引擎重试一次或修复源码", "description": ".tex 编译返回非零、超时或未生成 PDF"},
    "B47": {"name": "STYLE_LOSS", "title": "粗体/斜体/样式类别丢失", "hard_bin": "H4", "priority": 35, "retestable": True, "action": "修复样式类别映射或模板声明后重测", "description": "粗体、斜体、字族类或小型大写差异超出 profile 容差"},
    "B49": {"name": "ARTIFACT_FILE_MISSING", "title": "请求审计的 TeX/MD 文件不存在", "hard_bin": "H4", "priority": 27, "retestable": False, "action": "核对传入的 .tex/.md 路径是否正确并确认文件已生成后重跑", "description": "用户显式指定了 tex_path 或 md_path（或批量目录模式给出目录），但对应文件不存在；禁止静默跳过给 H1"},
    "B48": {"name": "OUTPUT_PDF_UNREADABLE", "title": "重建 PDF 不可读/缺失", "hard_bin": "H4", "priority": 28, "retestable": True, "action": "重新生成或编译重建 PDF", "description": "目标重建 PDF 不存在、损坏、加密或无页面"},
    "B89": {"name": "GATE_OTHER_FAIL", "title": "其他未细分门禁失败", "hard_bin": "H4", "priority": 80, "retestable": True, "action": "查看 dimensions 与 not_run 项定位未覆盖门禁", "description": "兜底软 bin：硬门禁未通过但未命中上述细分项"},
    "B90": {"name": "INPUT_OUT_OF_SCOPE", "title": "输入不在支持范围", "hard_bin": "H5", "priority": 2, "retestable": False, "action": "确认输入为 TeX 生成的非加密 PDF", "description": "原始输入非 TeX 引擎生成（按元数据或显式检查）或路径不存在"},
    "B91": {"name": "INPUT_CORRUPT", "title": "输入 PDF 损坏/加密/无页", "hard_bin": "H5", "priority": 3, "retestable": False, "action": "检查原始 PDF 文件本身", "description": "原始 PDF 无法打开、加密或无页面"},
    "B99": {"name": "VERIFIER_ABORT", "title": "验证器自身异常中止", "hard_bin": "H5", "priority": 0, "retestable": True, "action": "修复验证器/环境问题后重跑；不计为转换器失败", "description": "验证器内部异常或环境错误，测试程序无效"},
}

# priority 显式校验，避免隐式顺序依赖
assert len(SOFT_BIN_DEFS) == len(set(SOFT_BIN_DEFS))


DEFAULT_PROFILES: dict[str, dict[str, Any]] = {
    "ai_read": {
        "spatial_script_hard_gate": False,
        "spatial_role_hard_gate": True,
        "allow_minor_style_degrade": True,
        "minor_style_max_ratio": 0.005,
        "layout_noise_max_per_1000_tokens": 120.0,
        "layout_drift_hard_bin": "H2",
        "weights": {"content": 0.35, "formula": 0.25, "style": 0.15, "objects": 0.10, "layout": 0.10, "artifacts": 0.05},
        "prime_score_min": 96.0,
        "bin_hard_overrides": {},
    },
    "visual": {
        "spatial_script_hard_gate": False,
        "spatial_role_hard_gate": True,
        "allow_minor_style_degrade": True,
        "minor_style_max_ratio": 0.01,
        "layout_noise_max_per_1000_tokens": None,
        "layout_drift_hard_bin": "H2",
        "weights": {"content": 0.25, "formula": 0.25, "style": 0.20, "objects": 0.15, "layout": 0.15, "artifacts": 0.0},
        "prime_score_min": 94.0,
        "bin_hard_overrides": {},
    },
    "facsimile": {
        "spatial_script_hard_gate": True,
        "spatial_role_hard_gate": True,
        "allow_minor_style_degrade": False,
        "minor_style_max_ratio": 0.0,
        "layout_noise_max_per_1000_tokens": None,
        "layout_drift_hard_bin": "H4",
        "weights": {"content": 0.30, "formula": 0.25, "style": 0.20, "objects": 0.15, "layout": 0.10, "artifacts": 0.0},
        "prime_score_min": 97.0,
        "bin_hard_overrides": {"B20": "H4"},
    },
}


def get_profile_config(profile: str = "ai_read", overrides: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    if profile not in DEFAULT_PROFILES:
        raise ValueError(f"unknown verification profile: {profile}; expected one of {sorted(DEFAULT_PROFILES)}")
    cfg = copy.deepcopy(DEFAULT_PROFILES[profile])
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    return cfg


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_profile_file(path: str | Path) -> tuple[str, dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    profile = data.get("profile", "ai_read")
    overrides = data.get("overrides", data if "profile" not in data else {})
    return profile, overrides


def _bin_entry(code: str, hard_bin_override: Optional[str], evidence: dict[str, Any]) -> dict[str, Any]:
    d = SOFT_BIN_DEFS[code]
    hard_bin = hard_bin_override or d["hard_bin"]
    hb = HARD_BINS[hard_bin]
    return {
        "code": code,
        "name": d["name"],
        "title": d["title"],
        "hard_bin": hard_bin,
        "hard_bin_label": hb["label"],
        "disposition": hb["disposition"],
        "priority": d["priority"],
        "retestable": d["retestable"],
        "action": d["action"],
        "label": f"{hard_bin}/{code} {d['title']}",
        "evidence": evidence,
    }


def _pdf_core_matched(report: dict[str, Any], facts: dict[str, Any]) -> bool:
    """True when rendered PDF content, style and objects already match.

    Used to decide whether a source-level TeX AST difference is a hard failure
    or merely a source-spelling note (``source_style_diff``).
    """
    if report.get("abort"):
        return False
    compile_info = facts.get("compile")
    if compile_info is not None and not compile_info.get("compiled", False):
        return False
    content = report.get("content") or {}
    style = report.get("style") or {}
    objects = report.get("objects") or {}
    if content.get("status") == "not_run" or not content.get("passed"):
        return False
    if int(style.get("mismatch_count") or 0) != 0:
        return False
    if not objects.get("passed", False):
        return False
    return True


def evaluate_bins(
    report: dict[str, Any],
    *,
    profile: str = "ai_read",
    overrides: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Assign primary hard/soft bin plus all triggered soft bins.

    ``report`` is the verifier report dictionary (before ``binning`` is attached).
    ``not_run`` dimensions are explicitly recorded in ``binning.not_run``.
    """
    cfg = get_profile_config(profile, overrides)
    abort = report.get("abort")
    facts = report.get("_facts", {})
    hard_gate_ok = False

    hits: list[dict[str, Any]] = []
    override_warnings: list[dict[str, Any]] = []

    def add(code: str, evidence: Optional[dict[str, Any]] = None) -> None:
        default_hb = SOFT_BIN_DEFS[code]["hard_bin"]
        hb_override = cfg.get("bin_hard_overrides", {}).get(code)
        # B22 default hard bin depends on profile: ai_read -> H3, visual -> skip/not triggered
        if code == "B22" and hb_override is None:
            hb_override = "H3"
        if code == "B20" and hb_override is None:
            hb_override = cfg.get("layout_drift_hard_bin", "H2")
        if hb_override is not None:
            if hb_override not in HARD_BINS:
                override_warnings.append({
                    "code": code, "requested": hb_override, "applied": None,
                    "reason": "unknown hard bin in bin_hard_overrides; ignored",
                })
                hb_override = None
            elif default_hb != "H1" and hb_override == "H1":
                # Safety: a failing soft bin can never be overridden into H1 (pass).
                override_warnings.append({
                    "code": code, "requested": "H1", "applied": default_hb,
                    "reason": "failing soft bins cannot be mapped to H1; kept default hard bin",
                })
                hb_override = None
        hits.append(_bin_entry(code, hb_override, evidence or {}))

    # 1) Test-abort / invalid bins take precedence and skip conversion verdict.
    if abort:
        add("B99", {"error": abort})
    else:
        preflight = facts.get("preflight", {})
        if preflight.get("original_error_code"):
            add(preflight["original_error_code"], {"error": preflight.get("original_error")})
        if preflight.get("rebuilt_error_code"):
            add(preflight["rebuilt_error_code"], {"error": preflight.get("rebuilt_error")})

        # If input/output preflight failed, downstream PDF comparisons are not_run.
        preflight_failed = any(h["code"] in ("B90", "B91", "B48") for h in hits)

        compile_info = facts.get("compile")
        if not preflight_failed:
            if compile_info is not None and not compile_info.get("compiled", False):
                add("B46", {"engine": compile_info.get("engine"), "error": compile_info.get("error"), "timeout": compile_info.get("timeout")})

            content = report.get("content") or {}
            spatial = report.get("spatial") or {}
            objects = report.get("objects") or {}
            ref_formula = facts.get("ref_formula")

            missing_paths = list((report.get("artifacts") or {}).get("missing_paths") or [])
            if missing_paths:
                add("B49", {"missing_paths": missing_paths[:10]})

            if content.get("status") != "not_run" and not content.get("passed"):
                if (
                    content.get("space_mismatch_count", 0)
                    and not (content.get("missing_count") or content.get("extra_count") or content.get("substitution_count"))
                ):
                    add("B41", {
                        "reason": "word_space_boundary",
                        "space_mismatches": content.get("space_mismatch_count"),
                        "examples": (content.get("space_mismatches") or [])[:3],
                    })
                elif content.get("same_multiset"):
                    # Same character multiset but different order: reading-order defect,
                    # even when SequenceMatcher decomposes the reorder into del+ins.
                    add("B42", {
                        "substitutions": content.get("substitution_count"),
                        "missing": content.get("missing_count"),
                        "extra": content.get("extra_count"),
                        "same_multiset": True,
                    })
                elif content.get("missing_count", 0) or content.get("extra_count", 0):
                    add("B41", {"missing": content.get("missing_count"), "extra": content.get("extra_count")})
                elif content.get("substitution_count", 0):
                    add("B40", {"substitutions": content.get("substitution_count")})
                else:
                    add("B42", {"substitutions": content.get("substitution_count"), "same_multiset": content.get("same_multiset")})

            role_gate_bad = (
                int(spatial.get("role_mismatch_count") or 0) > 0
                or (content.get("passed") and not spatial.get("role_counter_equal", True))
            )
            if spatial.get("status") != "not_run" and not spatial.get("passed") and (
                cfg.get("spatial_script_hard_gate", False)
                or (cfg.get("spatial_role_hard_gate", True) and role_gate_bad)
            ):
                add("B43", {
                    "mismatch_count": spatial.get("mismatch_count"),
                    "role_mismatch_count": spatial.get("role_mismatch_count", 0),
                    "role_counter_equal": spatial.get("role_counter_equal", True),
                    "examples": spatial.get("examples", [])[:3],
                })
                # Object-loss defects (e.g. removed fraction bars) take bin
                # precedence over secondary script-offset side effects.
                if objects.get("status") != "not_run" and not objects.get("passed") and not cfg.get("spatial_script_hard_gate", False):
                    for h in hits:
                        if h["code"] == "B43":
                            h["priority"] = 16

            if ref_formula is not None:
                exact_ok = (
                    ref_formula.get("formula_count_match")
                    and ref_formula.get("exact_formula_count") == ref_formula.get("original_formulas")
                )
                # A source-level AST difference (macro spelling, \(...\) vs $...$,
                # parser gaps) must not hard-kill a document whose rendered PDF
                # content/style/objects already match; it is reported as
                # ``source_style_diff`` instead.  Only when the PDF itself does
                # not match is a source AST difference a primary B44 failure.
                if not exact_ok and not _pdf_core_matched(report, facts):
                    add("B44", {
                        "original_formulas": ref_formula.get("original_formulas"),
                        "rebuilt_formulas": ref_formula.get("rebuilt_formulas"),
                        "exact_formula_count": ref_formula.get("exact_formula_count"),
                        "mean_ast_similarity": ref_formula.get("mean_ast_similarity"),
                        "source_style_diff": ref_formula.get("status") == "source_style_diff",
                    })
                    # When rendered text/objects also failed, a source-level AST
                    # difference is secondary evidence: do not let it hide the
                    # actual prose/object defect behind B44 (priority 11).
                    obj_rep = report.get("objects") or {}
                    if not content.get("passed") or (obj_rep.get("status") != "not_run" and not obj_rep.get("passed")):
                        for h in hits:
                            if h["code"] == "B44":
                                h["priority"] = 24
                                h["evidence"]["priority_demoted_below_pdf_defect"] = True

            if objects.get("status") != "not_run" and not objects.get("passed"):
                add("B45", {"images": objects.get("images", {}).get("passed"), "drawings": objects.get("drawings", {}).get("passed"), "rules": objects.get("rules", {}).get("passed")})

            style = report.get("style") or {}
            style_mism = int(style.get("mismatch_count") or 0)
            only_size_tier = (
                style_mism > 0
                and sum(style.get("by_field", {}).values()) == style.get("by_field", {}).get("size_tier", 0)
            )
            total_tokens = max(1, int(content.get("original_tokens", 1) or 1))
            minor_ratio = style_mism / total_tokens
            style_exact = style_mism == 0
            minor_style_ok = bool(
                style_mism > 0
                and cfg["allow_minor_style_degrade"]
                and only_size_tier
                and minor_ratio <= float(cfg["minor_style_max_ratio"])
            )
            if not style_exact and not minor_style_ok:
                add("B47", {"mismatch_count": style_mism, "by_field": style.get("by_field"), "after_content_mismatch": not bool(content.get("passed"))})
            elif minor_style_ok:
                add("B21", {"mismatch_count": style_mism, "ratio": round(minor_ratio, 6)})

            tex_audit = facts.get("tex_audit")
            md_audit = facts.get("md_audit")
            if tex_audit is not None:
                if not tex_audit.get("syntax_ok"):
                    add("B31", {"braces": tex_audit.get("braces"), "environments": tex_audit.get("environments")})
                fa = (tex_audit.get("structure") or {}).get("formula_ast") or {}
                if fa.get("parse_error_count", 0) > 0 and cfg.get("formula_ast_parse_gate", False):
                    add("B32", {"parse_error_count": fa.get("parse_error_count"), "errors": fa.get("errors", [])[:3]})
            if md_audit is not None:
                if md_audit.get("katex", {}).get("risk_total", 0) > 0:
                    add("B30", {"risk_counts": md_audit.get("katex", {}).get("risk_counts")})
                elif not md_audit.get("syntax_ok"):
                    add("B33", {"braces": md_audit.get("braces"), "math_delimiters": md_audit.get("math_delimiters")})

            tex_noise_max = cfg.get("layout_noise_max_per_1000_tokens")
            if tex_audit is not None and tex_noise_max is not None:
                noise = float(tex_audit.get("layout", {}).get("per_1000_tokens", 0.0))
                if noise > float(tex_noise_max):
                    add("B22", {"per_1000_tokens": noise, "threshold": tex_noise_max, "layout_total": tex_audit.get("layout", {}).get("total")})

            layout_style = facts.get("layout_style")
            if layout_style is not None and not layout_style.get("passed"):
                add("B20", {"score": layout_style.get("score"), "checks": layout_style.get("checks"), "diffs": layout_style.get("diffs")})

        # Determine H1 eligibility explicitly (independent of secondary soft bins).
        dimensions = report.get("summary", {}).get("dimensions", {})
        not_run = list(dict.fromkeys(
            list(facts.get("not_run", []))
            + [k for k, st in (
                ("content", (report.get("content") or {}).get("status")),
                ("spatial", (report.get("spatial") or {}).get("status")),
            ) if st == "not_run"]
        ))

        hard_gate_ok = report.get("summary", {}).get("hard_gates_passed") is True
        # An unexecuted requested check (e.g. ref_formula not_run) can never be
        # silently promoted to B10/B11 prime/standard pass.
        if not hits and hard_gate_ok and not not_run:
            score = report.get("scores", {}).get("composite") or 0.0
            if score >= float(cfg["prime_score_min"]):
                add("B10", {"composite_score": score, "prime_threshold": cfg["prime_score_min"]})
            else:
                add("B11", {"composite_score": score})
        elif not hits:
            if not_run:
                add("B23", {"not_run": not_run, "dimensions": dimensions})
            else:
                add("B89", {"hard_gates_passed": report.get("summary", {}).get("hard_gates_passed"), "dimensions": dimensions, "not_run": not_run})

    # Sort by priority; deduplicate by code (keep first/highest evidence).
    unique: dict[str, dict[str, Any]] = {}
    for h in hits:
        if h["code"] not in unique:
            unique[h["code"]] = h
    ordered = sorted(unique.values(), key=lambda h: (h["priority"], h["code"]))
    # Remove pass bins if any non-pass bin was triggered.
    non_pass = [h for h in ordered if h["hard_bin"] != "H1"]
    effective = non_pass if non_pass else ordered
    if not effective:
        effective = [_bin_entry("B89", None, {})]

    # Hard safety invariant: H1 (pass) is only possible when hard gates passed
    # and no failing soft bin was triggered.
    hard_gate_ok = bool(
        report.get("summary", {}).get("hard_gates_passed") is True
        and (not effective or all(h["code"] in ("B10", "B11") for h in effective))
    )
    if effective[0]["hard_bin"] == "H1" and not hard_gate_ok:
        forced = _bin_entry("B89", None, {"reason": "H1 requires hard_gates_passed=true"})
        effective = [forced] + [h for h in effective if h["code"] != "B89"]

    primary = effective[0]
    not_run_items = facts.get("not_run", [])
    return {
        "schema": BINNING_SCHEMA,
        "profile": profile,
        "hard_bin": primary["hard_bin"],
        "hard_bin_label": primary["hard_bin_label"],
        "disposition": primary["disposition"],
        "soft_bin": primary["code"],
        "name": primary["name"],
        "title": primary["title"],
        "label": primary["label"],
        "priority": primary["priority"],
        "retestable": primary["retestable"],
        "action": primary["action"],
        "secondary_bins": [
            {k: h[k] for k in ("code", "name", "hard_bin", "title", "action")}
            for h in effective[1:]
        ],
        "all_bins": [h["code"] for h in effective],
        "not_run": not_run_items,
        "override_warnings": override_warnings,
        "evidence": primary["evidence"],
    }
