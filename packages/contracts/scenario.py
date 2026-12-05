from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    label: str = Field(min_length=1)
    origin_class: Literal["synthetic", "historically_anchored"]
    reference_cutoffs: list[AwareDatetime] = Field(min_length=1)


class PublishedScenario(Scenario):
    default_point: str
    default_cargo: str
