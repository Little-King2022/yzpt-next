"""Focused Agent tools for the same typed preprocessing requests used by Classic."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from pydantic import ValidationError
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from ..preprocess.tools import ControlPoint, PanelReading, Request
from ..schemas import JobView
from .context import AgentDependencies

Context = RunContext[AgentDependencies]
Submit = Callable[[Context, Request, dict[str, str] | None], Awaitable[JobView]]
Resampling = Literal["nearest", "bilinear", "cubic", "average", "mode"]


def register_correction_tools(tools: FunctionToolset[AgentDependencies], submit: Submit) -> None:
    async def correct(
        ctx: Context, tool: str, ids: list[str], revisions: list[str | None], **params
    ) -> JobView:
        if not ctx.deps.observation_id:
            raise ModelRetry("请先选择源影像所在观测")
        try:
            request = Request.model_validate(
                {
                    "type": "preprocess",
                    "params": {
                        "tool": tool,
                        "observation_id": ctx.deps.observation_id,
                        "inputs": [{"dataset_id": identifier} for identifier in ids],
                        **params,
                    },
                }
            )
        except ValidationError as exc:
            raise ModelRetry(exc.errors(include_input=False, include_url=False)[0]["msg"]) from exc
        versions = {
            identifier: version
            for identifier, version in zip(ids, revisions, strict=True)
            if version
        }
        return await submit(ctx, request, versions)

    @tools.tool
    async def calibrate_raster(
        ctx: Context,
        dataset_id: str,
        method: Literal["gain_offset", "empirical_line"],
        output_quantity: Literal["radiance", "toa_reflectance", "surface_reflectance"]
        | None = None,
        gains: list[float] | None = None,
        offsets: list[float] | None = None,
        panels: list[PanelReading] | None = None,
        name: str = "",
        source_revision: str | None = None,
    ) -> JobView:
        """Radiometric calibration of raw DN. Supply per-band gains and offsets or measured panel pairs."""
        return await correct(
            ctx,
            "radiometric",
            [dataset_id],
            [source_revision],
            method=method,
            output_quantity=output_quantity,
            gains=gains,
            offsets=offsets,
            panels=panels,
            name=name,
        )

    @tools.tool
    async def correct_atmosphere(
        ctx: Context,
        dataset_id: str,
        method: Literal["dos1", "sixs_coefficients"],
        input_quantity: Literal["toa_reflectance", "radiance"],
        dark_percentile: float = 0.01,
        dark_reflectance: float = 0.01,
        xa: list[float] | None = None,
        xb: list[float] | None = None,
        xc: list[float] | None = None,
        name: str = "",
        source_revision: str | None = None,
    ) -> JobView:
        """Atmospheric correction. DOS1 uses TOA reflectance. For a derived input use read_calibration_header's revision."""
        return await correct(
            ctx,
            "atmospheric",
            [dataset_id],
            [source_revision],
            method=method,
            input_quantity=input_quantity,
            dark_percentile=dark_percentile,
            dark_reflectance=dark_reflectance,
            xa=xa,
            xb=xb,
            xc=xc,
            name=name,
        )

    @tools.tool
    async def correct_geometry(
        ctx: Context,
        dataset_id: str,
        crs: str,
        points: list[ControlPoint],
        resolution: float | None = None,
        resampling: Resampling = "nearest",
        name: str = "",
        source_revision: str | None = None,
    ) -> JobView:
        """Geometric correction using actual source-CRS to target-CRS pairs. Resolution is in target units."""
        return await correct(
            ctx,
            "geometric",
            [dataset_id],
            [source_revision],
            crs=crs,
            points=points,
            resolution=resolution,
            resampling=resampling,
            name=name,
        )

    @tools.tool
    async def register_raster(
        ctx: Context,
        dataset_id: str,
        reference_dataset_id: str,
        method: Literal["affine", "automatic"],
        points: list[ControlPoint] | None = None,
        resampling: Resampling = "nearest",
        name: str = "",
        source_revision: str | None = None,
        reference_revision: str | None = None,
    ) -> JobView:
        """Register a moving raster on an exact reference grid. Cross-observation references require reference_revision."""
        return await correct(
            ctx,
            "registration",
            [dataset_id, reference_dataset_id],
            [source_revision, reference_revision],
            method=method,
            points=points or [],
            resampling=resampling,
            name=name,
        )
