"""Resolve a versioned carrier case against the selected published bundle."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import Field

from contracts.decision import UTC, AllocationCase, AllocationDemand, Bundle, Mass, Record, Resource
from contracts.event_replan import CarrierManifest, Depth, EventReplanInput, EventTrip, IceAdmission, OperatingScenario, Positive, RoadVehicle

YANA_CORRIDOR = "Яна · Усть-Куйга — Северный (№ 1399, 126 км)"
YANA_SHORTFALL_RATES = {1: 300, 2: 90, 3: 20}
YANA_UNIT_KG = 500


class _TripRule(Record):
    reserve_preparation: bool = False
    path_id: str
    empty_draft_cm: Depth | None = None
    full_draft_cm: Depth | None = None
    road_vehicle: RoadVehicle | None = None
    ice_admission: IceAdmission | None = None
    air_clearance_id: str | None = None
    fixed_cost_rub: Mass
    source_ref: str
    reserve: bool = False
    draft_curves: dict[str, tuple[Depth, Depth]] = Field(default_factory=dict)
    use_scenario_depth: bool = False
    allowed_lots: list[str] | None = None
    per_lot_cap_kg: dict[str, Mass] = Field(default_factory=dict)


class _CaseFile(Record):
    scenario_id: str
    known_at: UTC
    versions: dict[str, str]
    basin: str | None = Field(default=None, min_length=1)
    seasonal: bool = False
    scenario_weather: list[OperatingScenario] = Field(default_factory=list)
    weather_region: str | None = Field(default=None, min_length=1)
    unit_kg: Positive
    shortfall_rates: dict[int, Mass]
    protected_priorities: list[Positive]
    reserve_rule: Literal["approved_manifest_shortfall", "always"]
    stock_independent_reserve: bool = False
    dispatch_wind_limits: dict[str, Depth] = Field(default_factory=dict)
    indivisible_lots: list[str] = Field(default_factory=list)
    approved_paths: dict[str, str] | None = None
    trips: list[_TripRule]


def _data_dir() -> Path:
    return next(
        (root / "data" / "synthetic" for root in Path(__file__).resolve().parents
         if (root / "data" / "synthetic" / "carrier").is_dir()),
        Path("/app/data"),
    )


@dataclass(frozen=True)
class CarrierCase:
    manifest: AllocationCase | CarrierManifest
    fleet: list[Resource]
    trips: list[EventTrip]
    specification: _CaseFile

    @property
    def river_legs(self):
        return [leg for trip in self.trips for leg in trip.path.legs if leg.mode == "river" and leg.operation == "sail"]

    @property
    def versions(self) -> dict[str, str]:
        geographical = {"basin": self.basin, "weather_region": self.weather_region}
        return self.specification.versions | {key: value for key, value in geographical.items() if value is not None}

    @property
    def basin(self) -> str | None:
        return self.specification.basin

    @property
    def weather_region(self) -> str | None:
        if self.specification.seasonal:
            return None
        return self.specification.weather_region or self.basin

    @property
    def dispatch_wind_limits(self) -> dict[str, float]:
        return self.specification.dispatch_wind_limits

    @property
    def unit_kg(self) -> int:
        return self.specification.unit_kg

    @property
    def shortfall_rates(self) -> dict[int, int]:
        return self.specification.shortfall_rates

    def make_input(self, *, as_of: datetime, revision: str, **extra) -> EventReplanInput:
        return EventReplanInput(
            as_of=as_of, revision=revision, manifest=self.manifest, fleet=self.fleet, trips=self.trips,
            unit_kg=self.unit_kg, shortfall_rates=self.shortfall_rates, versions=self.versions,
            reserve_rule=self.specification.reserve_rule, protected_priorities=self.specification.protected_priorities,
            independent_reserve=self.specification.stock_independent_reserve,
            reserve_caps_kg={
                demand.shipment.lot: demand.shipment.reserve_kg for demand in self.manifest.demands
            } if self.specification.stock_independent_reserve else {},
            **{"events": [], "indivisible_lots": self.specification.indivisible_lots, **extra},
        )


class CarrierCaseUnavailable(ValueError):
    """Published monitoring scenario without a joint-planning configuration."""


def prepare_carrier_case(bundle: Bundle, data_dir: Path | None = None) -> CarrierCase:
    if not bundle.id or Path(bundle.id).name != bundle.id or bundle.id in {".", ".."}:
        raise ValueError(f"Нет версии параметров общего расчёта для {bundle.id}")
    template = bundle.carrier_template or bundle.id
    if Path(template).name != template or template in {".", ".."}:
        raise ValueError("Invalid carrier profile")
    file = (data_dir or _data_dir()) / "carrier" / f"{template}.json"
    try:
        specification = _CaseFile.model_validate_json(file.read_text())
    except FileNotFoundError as error:
        raise CarrierCaseUnavailable(f"Отсутствует версия параметров перевозчика {file.name}") from error
    if specification.scenario_id != template:
        raise ValueError("Конфигурация перевозчика относится к другому сценарию")
    shipment = bundle.shipment
    allocation = bundle.allocation
    known_at = max(bundle.known_at, specification.known_at, allocation.known_at if allocation else bundle.known_at)
    if allocation is not None:
        manifest = allocation.model_copy(update={"known_at": known_at})
    else:
        amounts = shipment.mass_kg - (shipment.reserve_kg if specification.stock_independent_reserve else 0)
        manifest = CarrierManifest(
            known_at=known_at,
            source_ref=f"Учебные утверждённые назначения из версии {bundle.id}",
            demands=[AllocationDemand(
                shipment=shipment, cargo_label=bundle.cargos[shipment.cargo], planned_kg=amounts,
            ), *bundle.companion_demands],
            approved_paths={shipment.lot: shipment.baseline.id, **{
                d.shipment.lot: d.shipment.baseline.id for d in bundle.companion_demands
            }},
        )
    if specification.approved_paths is not None:
        if set(specification.approved_paths) != {demand.shipment.lot for demand in manifest.demands}:
            raise ValueError("Утверждённое назначение требуется для каждой партии манифеста")
        manifest = CarrierManifest(
            known_at=manifest.known_at, source_ref=manifest.source_ref, demands=manifest.demands,
            approved_paths=specification.approved_paths,
        )
    paths = {path.id: path for path in [shipment.baseline, *shipment.alternatives, *shipment.contingency_paths]}
    for demand in manifest.demands:
        lot = demand.shipment
        for path in [lot.baseline, *lot.alternatives, *lot.contingency_paths]:
            existing = paths.get(path.id)
            if existing is not None and existing != path:
                raise ValueError(f"В манифесте заданы разные маршруты с ID {path.id}")
            paths[path.id] = path

    trips = []
    for rule in specification.trips:
        if rule.path_id not in paths:
            raise ValueError(f"В версии плана отсутствует рейс {rule.path_id}")
        trips.append(EventTrip(path=paths[rule.path_id], **rule.model_dump(exclude={"path_id"})))
    fleet_ids = {rid for trip in trips for leg in trip.path.legs for rid in leg.resources}
    fleet = [resource for resource in bundle.resources if resource.id in fleet_ids]
    if len(fleet) != len(fleet_ids):
        raise ValueError("В версии плана отсутствует ресурс одного из учебных рейсов")
    return CarrierCase(manifest, fleet, trips, specification)


def prepare_yana_case(bundle: Bundle) -> tuple[AllocationCase, list[Resource], list[EventTrip]]:
    case = prepare_carrier_case(bundle)
    if not isinstance(case.manifest, AllocationCase):
        raise ValueError("В версии Яны нет манифеста общего рейса")
    return case.manifest, case.fleet, case.trips
