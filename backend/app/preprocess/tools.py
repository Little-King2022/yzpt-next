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


class PanelReading(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    dn: list[float] = Field(min_length=1)
    reflectance: list[Annotated[float, Field(ge=0, le=1)]] = Field(min_length=1)


class ControlPoint(BaseModel):
    """Source raster CRS coordinates and destination CRS coordinates, in traditional x/y order."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    id: str = Field(min_length=1, max_length=128)
    src_x: float
    src_y: float
    dst_x: float
    dst_y: float


class Correction(Base):
    @model_validator(mode="after")
    def correction_inputs(self):
        expected = 2 if self.tool == "registration" else 1
        if (len(self.inputs) != expected or any(not item.dataset_id or item.bands is not None
                                               for item in self.inputs)
                or len({item.dataset_id for item in self.inputs}) != expected):
            raise ValueError("请选择源栅格的所有波段，配准另需一幅不同的参考栅格")
        return self


class Radiometric(Correction):
    tool: Literal["radiometric"]
    method: Literal["gain_offset", "empirical_line"]
    output_quantity: Literal["radiance", "toa_reflectance", "surface_reflectance"] | None = None
    gains: list[float] | None = None
    offsets: list[float] | None = None
    panels: list[PanelReading] | None = Field(default=None, min_length=2)

    @model_validator(mode="after")
    def calibration(self):
        if self.method == "gain_offset":
            if (not self.gains or not self.offsets or len(self.gains) != len(self.offsets)
                    or not self.output_quantity or self.panels is not None):
                raise ValueError("请逐波段给出增益、偏移和定标后的物理量")
        elif (not self.panels or self.gains is not None or self.offsets is not None
              or self.output_quantity not in (None, "surface_reflectance")):
            raise ValueError("经验线法需要至少两块标定板的实测 DN 与已知反射率")
        return self


class Atmospheric(Correction):
    tool: Literal["atmospheric"]
    method: Literal["dos1", "sixs_coefficients"]
    input_quantity: Literal["toa_reflectance", "radiance"]
    dark_percentile: float = Field(default=0.01, gt=0, le=5, description="Lower-tail percentile in percent")
    dark_reflectance: float = Field(default=0.01, ge=0, lt=1)
    xa: list[float] | None = None
    xb: list[float] | None = None
    xc: list[float] | None = None

    @model_validator(mode="after")
    def atmospheric_method(self):
        if self.method == "dos1":
            if self.input_quantity != "toa_reflectance" or any(v is not None for v in (self.xa, self.xb, self.xc)):
                raise ValueError("DOS1 需要已校正太阳高度角的大气顶反射率")
        elif (self.input_quantity != "radiance" or not self.xa or not self.xb or not self.xc
              or len({len(self.xa), len(self.xb), len(self.xc)}) != 1):
            raise ValueError("6S 校正需要入瞳辐亮度以及逐波段的大气系数 xa、xb、xc")
        return self


class SpatialCorrection(Correction):
    method: Literal["affine"] = "affine"
    points: list[ControlPoint] = Field(min_length=3, max_length=4096)


class Geometric(SpatialCorrection):
    tool: Literal["geometric"]
    crs: str
    resolution: float | None = Field(default=None, gt=0)

    @field_validator("crs")
    @classmethod
    def valid_target_crs(cls, value: str):
        return Reproject.valid_crs(value)


class Registration(Correction):
    """Place the source on the exact grid of the second (reference) input."""

    tool: Literal["registration"]
    method: Literal["affine", "automatic"] = "affine"
    points: list[ControlPoint] = Field(default_factory=list, max_length=4096)

    @model_validator(mode="after")
    def registration_points(self):
        if self.method == "affine" and len(self.points) < 3:
            raise ValueError("手动配准至少需要三对控制点")
        if self.method == "automatic" and self.points:
            raise ValueError("使用已有控制点时请选择手动配准")
        return self


Parameters = Annotated[
    Reproject | Resample | Standardize | Mosaic | Stack | Clip | PlotSplit | Convert
    | Radiometric | Atmospheric | Geometric | Registration,
    Field(discriminator="tool"),
]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["preprocess"]
    params: Parameters
