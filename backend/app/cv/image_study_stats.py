"""Repeated-measures statistics with explicit experimental-unit and missing-data policy."""

from __future__ import annotations

from pathlib import Path

from ..core import UserError, inside, now
from . import dataset
from .image_study import TRAITS, ImageStudyAnalysis


def repeated_table(frame, trait: str, *, time_bin: str, missing: str):
    import numpy as np

    if frame.duplicated(["subject", "time"]).any():
        raise UserError("植株时间点重复，不能重复计入检验", "image_series_duplicate")
    if frame.groupby("subject")["group"].nunique().max() != 1:
        raise UserError("同一植株不能属于多个组", "image_series_group")
    frame = frame.copy()
    original = frame.pivot(index="subject", columns="time", values=trait)
    original = original.where(np.isfinite(original))
    incomplete = set(original.index[original.isna().any(axis=1)].astype(str))
    if time_bin == "day":
        # Half-day observations are technical repeats within the same day, not extra plants.
        frame["time"] = np.ceil(frame["time"])
    values = frame[trait].where(np.isfinite(frame[trait]))
    frame[trait] = values
    # A missing within-day observation makes that plant-day incomplete rather than silently averaged.
    reduced = frame.groupby(["subject", "group", "time"], as_index=False)[trait].agg(
        lambda series: series.mean() if series.notna().all() else float("nan"))
    pivot = reduced.pivot(index="subject", columns="time", values=trait)
    excluded = sorted(incomplete | set(pivot.index[pivot.isna().any(axis=1)].astype(str)))
    if excluded and missing == "error":
        raise UserError(f"{len(excluded)} 株的时序不完整，请明确选择完整植株分析", "image_series_incomplete")
    reduced = reduced[~reduced.subject.isin(excluded)]
    counts = reduced.groupby("group").subject.nunique()
    if len(counts) < 2 or min(counts) < 2 or reduced.time.nunique() < 2:
        raise UserError("重复测量分析需要至少两组、每组两株及两个时间点", "image_series_design")
    if set(counts.index) != set(frame.group):
        raise UserError("缺失值处理导致整组丢失", "image_series_group_missing")
    return reduced, excluded, counts


def analyze(root: Path, folder: Path, params: dict, progress, cancel) -> dict:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd
    import pingouin as pg

    plt.rcParams["font.family"] = "DejaVu Sans"

    body = ImageStudyAnalysis.model_validate(params["request"])
    source = params["source"]
    reference = next(p for p in source["files"] if p.endswith("/phenotypes.csv"))
    path = inside(root, reference)
    if dataset.file_digest(path) != source["summary"]["csv_sha256"]:
        raise UserError("表型表已改变，请重新提取", "image_series_csv_changed", 409)
    frame = pd.read_csv(path, dtype={"subject": str, "group": str})
    data, excluded, counts = repeated_table(frame, body.trait, time_bin=body.time_bin, missing=body.missing)
    progress(0.1, "核验重复测量设计")
    if cancel.is_set():
        raise UserError("已取消", "cancelled")
    anova = pg.mixed_anova(data=data, dv=body.trait, within="time", between="group", subject="subject",
                           correction=True, effsize="np2")
    # One mean per plant gives Tukey-Kramer the biological replication, not all image rows.
    means = data.groupby(["subject", "group"], as_index=False)[body.trait].mean()
    tukey = pg.pairwise_tukey(data=means, dv=body.trait, between="group", effsize="hedges")
    anova.to_csv(folder / "mixed_anova.csv", index=False, encoding="utf-8-sig")
    tukey.to_csv(folder / "tukey_kramer.csv", index=False, encoding="utf-8-sig")
    means.to_csv(folder / "subject_means.csv", index=False, encoding="utf-8-sig")
    data.to_csv(folder / "analysis_input.csv", index=False, encoding="utf-8-sig")
    summaries = []
    for index, trait in enumerate(TRAITS):
        if cancel.is_set():
            raise UserError("已取消", "cancelled")
        plot_data = frame.copy()
        if body.time_bin == "day":
            plot_data["time"] = np.ceil(plot_data.time)
        plot_data = plot_data.groupby(["subject", "group", "time"], as_index=False)[trait].mean()
        summary = plot_data.groupby(["group", "time"])[trait].agg(["mean", "std", "count"]).reset_index()
        summary["trait"] = trait
        summaries.append(summary)
        fig, ax = plt.subplots(figsize=(10, 6), layout="constrained")
        for group, part in summary.groupby("group", sort=True):
            x, mean = part.time.to_numpy(), part["mean"].to_numpy()
            sd = part["std"].to_numpy()
            line, = ax.plot(x, mean, label=str(group), linewidth=1.8)
            ax.fill_between(x, mean - sd, mean + sd, alpha=0.14, color=line.get_color())
        unit = "cm²" if "area" in trait else ("cm" if trait in {"diameter", "perimeter"} else "")
        ax.set(xlabel="Day" if body.time_bin == "day" else source["recipe"]["request"]["time_column"],
               ylabel=f"{trait} ({unit})" if unit else trait, title="Mean ± SD across plants")
        ax.legend(title="Group", frameon=False)
        ax.spines[["top", "right"]].set_visible(False)
        fig.savefig(folder / f"{trait}.png", dpi=180)
        plt.close(fig)
        progress(0.2 + 0.7 * (index + 1) / len(TRAITS), "生成生长曲线")
    pd.concat(summaries).to_csv(folder / "growth_summary.csv", index=False, encoding="utf-8-sig")
    ranking = means.groupby("group")[body.trait].agg(["mean", "std", "count"]).sort_values("mean", ascending=False)
    def records(table):
        # DataFrame.to_json rounds small corrected p values to zero at its default precision.
        return table.astype(object).where(table.notna(), None).to_dict(orient="records")

    warnings = ["Tukey–Kramer 比较各植株跨时间均值，不代表逐日组间检验。",
                "曲线汇总各时点有效植株；推断检验使用已记录的完整植株集合。",
                "分割结果不是人工真值，准确率未经验证。"]
    if counts.nunique() > 1:
        warnings.append("各组植株数不相等，Pingouin 混合设计 ANOVA 使用 II 型平方和。")
    quality = {"missing_by_trait": {trait: int(frame[trait].isna().sum()) for trait in TRAITS}}
    if "qc" in frame:
        quality["flags"] = {str(key): int(value) for key, value in frame.qc.value_counts().items()}
    if "overlap_pixels" in frame:
        quality.update({"overlapping_image_count": int((frame.overlap_pixels > 0).sum()),
                        "overlap_pixels_total": int(frame.overlap_pixels.sum()),
                        "overlap_pixels_max": int(frame.overlap_pixels.max())})
        scale = source.get("recipe", {}).get("request", {}).get("pixel_size_cm")
        if scale:
            ratios = frame.overlap_pixels / (frame.projected_leaf_area / scale**2)
            finite = ratios.where(np.isfinite(ratios)).dropna()
            quality["max_overlap_to_reported_area_pixels_ratio"] = float(finite.max()) if len(finite) else None
            quality["overlap_ratio_definition"] = "重叠像素数 / 已报告投影面积像素数，不等于并集与 XOR 的面积差比例。"
        if quality["overlapping_image_count"]:
            warnings.append("存在实例重叠，历史 XOR 面积可能小于掩膜并集；不能将两种面积口径视为相同。")
    report = {"trait": body.trait, "time_bin": body.time_bin, "subject_counts": counts.to_dict(),
              "excluded_subjects": excluded, "time_count": int(data.time.nunique()),
              "anova": records(anova),
              "tukey_kramer": records(tukey),
              "ranking": records(ranking.reset_index()),
              "quality": quality, "warnings": warnings, "pingouin_version": pg.__version__,
              "source_csv_sha256": dataset.file_digest(path)}
    dataset.write_document(folder / "statistics.json", report)
    return {"id": params["_job_id"], "name": params["name"], "kind": "analysis", "created_at": now(),
            "source_study_id": params["source_study_id"], "image_count": len(frame),
            "subject_count": int(data.subject.nunique()), "summary": report,
            "recipe": {"analysis": body.model_dump(), "source_study_id": params["source_study_id"]}}
