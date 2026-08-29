"""指标知识层的数据模型（见 docs/11-metrics-layer.md）。"""

from typing import Optional

from pydantic import BaseModel, Field, model_validator


class MetricCaliber(BaseModel):
    """指标的一个口径 (caliber)。"""
    name: str
    definition: str = ""
    formula: str = ""
    sql_template: str = ""
    referenced_columns: list[str] = Field(default_factory=list)
    is_default: bool = False


class Metric(BaseModel):
    """一个业务指标实体，包含零个或多个口径。"""
    name: str
    synonyms: list[str] = Field(default_factory=list)
    description: str = ""
    default_caliber: Optional[str] = None
    calibers: list[MetricCaliber] = Field(default_factory=list)

    @model_validator(mode="after")
    def normalize_default_caliber(self):
        """让指标级默认口径与口径项的 ``is_default`` 保持单一一致。"""
        marked = [caliber.name for caliber in self.calibers if caliber.is_default]
        if len(marked) > 1:
            raise ValueError("A metric can have only one default caliber")
        if self.default_caliber is None and marked:
            self.default_caliber = marked[0]
        if self.default_caliber is not None:
            names = {caliber.name for caliber in self.calibers}
            if self.default_caliber not in names:
                raise ValueError("default_caliber must reference an existing caliber")
            for caliber in self.calibers:
                caliber.is_default = caliber.name == self.default_caliber
        return self
