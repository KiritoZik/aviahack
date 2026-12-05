"""Portable read-only record of a saved decision and its dated execution documents."""

from collections import Counter
from typing import Literal

from contracts.decision import UTC, Evidence, Record
from contracts.event_replan import EventPlan, EventReplanInput, ReachDepthEvent, ResourceDisruption, SeasonalNotice
from fastapi import APIRouter, HTTPException, Response

from arcticflow.api.carrier import Actor, database
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import ReplayDecision, ReplayExecution, ReplaySnapshot, Run
from arcticflow.monitoring.scheduling import public_snapshot, required_record

router = APIRouter(prefix="/api/v1/carrier", tags=["carrier-replay"])


class CostedTrip(Record):
    path_id: str
    source_ref: str
    rate_rub_per_kg: float
    fixed_cost_rub: int
    road_vehicle_source: str | None
    ice_admission_source: str | None


class EvidenceSources(Record):
    manifest_source_ref: str
    manifest_known_at: UTC
    load_step_kg: int
    protected_priorities: list[int]
    shortfall_rates_rub_per_kg_by_priority: dict[int, int]
    rate_basis: str
    trips: list[CostedTrip]
    manual_soundings: list[ReachDepthEvent]
    seasonal_notices: list[SeasonalNotice]
    resource_disruptions: list[ResourceDisruption]
    waterway_reports: list[Evidence]


class PlanTotals(Record):
    delivered_kg: int
    remaining_kg: int
    direct_cost_rub: int
    shortfall_cost_rub: int
    total_cost_rub: int

    @classmethod
    def from_plan(cls, plan: EventPlan):
        return cls.model_validate(plan.model_dump(include=set(cls.model_fields)))


class AssignmentBalance(Record):
    lot_id: str
    assigned_kg: int
    accepted_kg: int
    outstanding_kg: int


class DecisionExport(Record):
    schema_version: Literal["carrier-decision-export-v1"] = "carrier-decision-export-v1"
    decision: ReplayDecision
    snapshot: ReplaySnapshot
    units: dict[str, str]
    baseline: PlanTotals
    modeled_effect_rub: int
    sources: EvidenceSources
    executions_as_of: UTC
    executions: list[ReplayExecution]
    assignment_balances: list[AssignmentBalance]


def source_summary(inputs: EventReplanInput, plan: EventPlan) -> EvidenceSources:
    used_trips = {trip.path.id: trip for trip in inputs.trips}
    chosen_trips = {
        move.path_id: move.trip_configuration or used_trips.get(move.path_id)
        for move in [*plan.moves, *plan.retained_moves]
    }
    trips = [trip for trip in chosen_trips.values() if trip is not None]
    segments = {leg.segment for trip in trips for leg in trip.path.legs}
    sections = {leg.section_id for trip in trips for leg in trip.path.legs}
    return EvidenceSources(
        manifest_source_ref=inputs.manifest.source_ref,
        manifest_known_at=inputs.manifest.known_at,
        load_step_kg=inputs.unit_kg,
        protected_priorities=inputs.protected_priorities,
        shortfall_rates_rub_per_kg_by_priority=inputs.shortfall_rates,
        rate_basis="Ставки и последствия остатка заданы сценарием перевозки.",
        trips=[
            CostedTrip(
                path_id=trip.path.id, source_ref=trip.source_ref,
                rate_rub_per_kg=trip.path.rate_rub_kg, fixed_cost_rub=trip.fixed_cost_rub,
                road_vehicle_source=trip.road_vehicle.source_ref if trip.road_vehicle else None,
                ice_admission_source=trip.ice_admission.source_ref if trip.ice_admission else None,
            )
            for trip in trips
        ],
        manual_soundings=[event for event in inputs.events if event.segment in segments],
        seasonal_notices=[notice for notice in inputs.seasonal_notices if notice.section_id in sections],
        resource_disruptions=inputs.disruptions,
        waterway_reports=[report for report in inputs.reports if report.segment in segments],
    )


def assignment_balances(plan: EventPlan, executions: list[ReplayExecution]) -> list[AssignmentBalance]:
    assigned, accepted = Counter(), Counter()
    for move in plan.moves:
        for portion in move.assignments:
            assigned[portion.lot] += portion.kg
    for act in executions:
        if act.kind == "final":
            accepted[act.lot_id] += act.accepted_kg
    return [
        AssignmentBalance(
            lot_id=lot, assigned_kg=kg, accepted_kg=accepted[lot], outstanding_kg=max(0, kg - accepted[lot])
        )
        for lot, kg in assigned.items()
    ]


@router.get("/decisions/{identifier}/export", response_model=DecisionExport)
def export_decision(identifier: str, as_of: UTC, actor: Actor, response: Response) -> DecisionExport:
    with database() as connection:
        decision = ReplayDecision.model_validate(required_record(connection, "decision", identifier))
        run = Run.model_validate(required_record(connection, "run", decision.planning_run_id))
        record = required_record(connection, "snapshot", decision.snapshot_id)
        snapshot = public_snapshot(record)
        if run.snapshot_id != snapshot.id or not (decision.as_of == run.preview.as_of == snapshot.as_of):
            raise HTTPException(409, "carrier_snapshot_run_mismatch")
        executions = [
            ReplayExecution.model_validate(row)
            for row in ledger.executions(connection, as_of)
            if row["decision_id"] == identifier
        ]
    inputs = EventReplanInput.model_validate(record["after_input"])
    baseline = PlanTotals.from_plan(run.preview.after.baseline)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Disposition"] = 'attachment; filename="arcticflow-decision.json"'
    return DecisionExport(
        decision=decision, snapshot=snapshot, units={
            "mass": "кг", "volume": "м³", "depth": "см", "cost": "руб.", "unit_rate": "руб./кг", "time": "UTC",
        },
        baseline=baseline, modeled_effect_rub=baseline.total_cost_rub - decision.plan.total_cost_rub,
        sources=source_summary(inputs, decision.plan),
        executions_as_of=as_of, executions=executions, assignment_balances=assignment_balances(decision.plan, executions),
    )
