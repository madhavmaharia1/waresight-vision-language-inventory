"""Pydantic schemas. These double as (1) the JSON schema handed to the server for constrained
decoding and (2) the validation gate between untrusted model output and the database."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

LoadState = Literal["loaded", "partial", "empty_pallet"]
DamageFlag = Literal["crushed_box", "torn_wrap", "tilted_load", "broken_pallet", "wet", "other"]

_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _clean(value: str | None) -> str | None:
    """Strip control characters and collapse whitespace. Label text is untrusted input."""
    if value is None:
        return None
    value = _CTRL.sub("", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value or None


class PalletObservation(BaseModel):
    load_state: LoadState
    label_text: str | None = Field(max_length=200)
    sku: str | None = Field(max_length=64)
    stack_layers: int | None = Field(ge=0, le=20)
    damage: list[DamageFlag]
    legible: bool
    confidence: float = Field(ge=0.0, le=1.0)

    @field_validator("label_text", mode="after")
    @classmethod
    def _label(cls, v):
        return _clean(v)

    @field_validator("sku", mode="after")
    @classmethod
    def _sku(cls, v):
        v = _clean(v)
        return v.upper() if v else None


class SceneReading(BaseModel):
    pallet_count: int = Field(ge=0, le=50)
    pallets: list[PalletObservation]
    scene_confidence: float = Field(ge=0.0, le=1.0)
    notes: str | None = Field(max_length=300)

    @field_validator("notes", mode="after")
    @classmethod
    def _notes(cls, v):
        return _clean(v)


def scene_json_schema() -> dict:
    return SceneReading.model_json_schema()
