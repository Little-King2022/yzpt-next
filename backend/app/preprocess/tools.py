from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    dataset_id: str | None = None
    path: str | None = None
    bands: list[int] | None = None

    @model_validator(mode="after")
    def reference(self):
        if bool(self.dataset_id) == bool(self.path):
            raise ValueError("须选择一个数据集或文件")
        if self.bands is not None and (not self.bands or min(self.bands) < 1):
            raise ValueError("波段序号无效")
        return self


class Base(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    observation_id: str
    target_observation_id: str | None = None
    inputs: list[Input] = Field(min_length=1)
    name: str = ""
    resampling: Literal["nearest", "bilinear", "cubic", "average", "mode"] = "nearest"


class Reproject(Base):
    tool: Literal["reproject"]
    crs: str
    resolution: float | None = Field(default=None, gt=0)

    @field_validator("crs")
    @classmethod
    def valid_crs(cls, value: str):
        from pyproj import CRS

        try:
            return CRS.from_user_input(value).to_string()
        except Exception as error:
            raise ValueError("坐标系无效") from error


class Resample(Base):
    tool: Literal["resample"]
    resolution: float = Field(gt=0)


class Standardize(Base):
    tool: Literal["standardize"]
    crs: str
    resolution: float = Field(gt=0)
    dtype: Literal["uint8", "uint16", "int16", "uint32", "float32", "float64"] = "uint16"
    nodata: float = 0
    name_template: str = "{name}"

    @model_validator(mode="after")
    def valid_standard(self):
        import string

        import numpy as np

        self.crs = Reproject.valid_crs(self.crs)
        if self.dtype.startswith(("uint", "int")):
            bounds = np.iinfo(self.dtype)
            if not bounds.min <= self.nodata <= bounds.max or self.nodata != int(self.nodata):
                raise ValueError("NoData 超出数据类型范围")
        try:
            for _, field, spec, conversion in string.Formatter().parse(self.name_template):
                if field is not None and (
                    field not in {"observation", "date", "sensor", "name"} or spec or conversion
                ):
                    raise ValueError("命名模板无效")
        except ValueError as error:
            raise ValueError("命名模板无效") from error
        return self


class Mosaic(Base):
    tool: Literal["mosaic"]
    resolution_mode: Literal["highest", "lowest", "first", "custom"] = "first"
    resolution: float | None = Field(default=None, gt=0)
    overlap: Literal["first", "last", "min", "max"] = "first"

    @model_validator(mode="after")
    def custom_resolution(self):
        if self.resolution_mode == "custom" and self.resolution is None:
            raise ValueError("自定义分辨率不能为空")
        return self


class Stack(Base):
    tool: Literal["stack"]
    sensor_profile_id: str | None = None


class Clip(Base):
    tool: Literal["clip"]
    bbox: tuple[float, float, float, float] | None = None
    bbox_crs: str = "EPSG:3857"
    plot_ids: list[str] | None = None
    field_id: str | None = None
    vector_dataset_id: str | None = None
    mask_path: str | None = None
    mask_outside: bool = True

    @model_validator(mode="after")
    def bounds_or_mask(self):
        if self.bbox and (self.bbox[0] >= self.bbox[2] or self.bbox[1] >= self.bbox[3]):
            raise ValueError("裁剪范围无效")
        return self


class PlotSplit(Base):
    tool: Literal["plot_split"]
    plot_ids: list[str] | None = None
    buffer_m: float = 0
    mask_outside: bool = True

    @model_validator(mode="after")
    def single_input(self):
        if len(self.inputs) != 1 or not self.inputs[0].dataset_id:
            raise ValueError("小区分割须选择一个栅格数据集")
        return self


class Convert(Base):
    tool: Literal["convert"]
    output_directory: str
    format: Literal["GeoTIFF", "COG", "ERDAS IMG", "ENVI", "PNG", "JPEG"] = "COG"
    add_to_observation: bool = False


Parameters = Annotated[
    Reproject | Resample | Standardize | Mosaic | Stack | Clip | PlotSplit | Convert,
    Field(discriminator="tool"),
]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["preprocess"]
    params: Parameters
