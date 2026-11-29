"""Amostras do quadro que o navegador desenhou, usadas na comparação com o vídeo."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StrictBool


class RenderSample(BaseModel):
    model_config = ConfigDict(extra="forbid")

    at: FiniteFloat = Field(ge=0)
    seq: int = Field(ge=0)
    x: FiniteFloat
    y: FiniteFloat
    z: FiniteFloat
    known: StrictBool
    camera_axes: int = Field(ge=0, le=7)
    state: Annotated[str, Field(pattern=r"^[A-Z_]{1,16}$")] | None
    stage: int | None
    job: Annotated[str, Field(pattern=r"^[a-f0-9]{16}$")] | None
    line: Annotated[int, Field(ge=0)] | None
    program_time: Annotated[FiniteFloat, Field(ge=0)] | None


class RenderTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    view: str = Field(pattern=r"^[a-f0-9]{16}$")
    samples: list[RenderSample] = Field(min_length=1, max_length=20)
