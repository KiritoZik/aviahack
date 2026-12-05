"""Published out-of-sample quality of the operating water forecast."""

from datetime import date
from typing import Literal

from contracts.decision import Record
from pydantic import Field

METHOD_VERSION = "river-adaptive-trend-v1"
METHOD = (
    "Адаптивный статистический прогноз. X(t+h) = X(t) + w × h × (H(t) − H(t−3)) / 3. "
    "X — местный промер глубины или уровень поста, H — уровень поста, t — местная дата замера. "
    "Вес выбирается из 0, 0,25, 0,5, 0,75 и 1 по доступным прошлым ошибкам. "
    "При нехватке данных или проигрыше адаптивного прогноза используется последнее известное значение."
)
LOWER_METHOD = (
    "Для глубины из центра вычитается положительная часть эмпирического 80-го процентиля "
    "ошибок «прогноз минус промер». Поправка доступна с восьми прошлых ошибок на том же горизонте. "
    "Покрытие показывает, в скольких проверенных случаях промер достиг осторожной оценки."
)


class HorizonQuality(Record):
    lead_days: Literal[1, 3, 5]
    target_start: date | None
    target_end: date | None
    n: int = Field(ge=0)
    mae_cm: float | None = Field(ge=0)
    persistence_mae_cm: float | None = Field(ge=0)
    overestimates: int = Field(ge=0)
    overestimates_gt_10_cm: int = Field(ge=0)
    lower_n: int = Field(ge=0)
    lower_covered: int = Field(ge=0)
    lower_start: date | None
    lower_end: date | None


class SeriesQuality(Record):
    id: str
    label: str
    quantity: Literal["level_cm", "depth_cm"]
    source: str
    source_ref: str
    availability_basis: str
    horizons: list[HorizonQuality]


class WaterQuality(Record):
    version: Literal["water-quality-v1"] = "water-quality-v1"
    method_version: Literal["river-adaptive-trend-v1"] = METHOD_VERSION
    method: str = METHOD
    lower_method: str = LOWER_METHOD
    inputs_sha256: dict[str, str]
    forecast_code_sha256: dict[str, str]
    series: list[SeriesQuality]
