"""Reproduce the carrier experiments and independently certify the 104 cm optimum."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
from fractions import Fraction as F
import gzip
from hashlib import sha256
from io import BytesIO, StringIO
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import create_engine

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import (
    DEMO_OBSERVATION,
    DecisionRequest,
    ExecutionRequest,
    RunRequest,
    SnapshotRequest,
    input_pair,
    replay_observation,
)
from arcticflow.monitoring.facts import lot_states
from arcticflow.monitoring.release_view import release_view
from arcticflow.monitoring.seed import load, load_packages
from contracts.decision import Booking, Bundle
from contracts.event_replan import EventReplanInput
from forecast.operating import DEFAULT_ARCHIVE, get_operating_archive
from logistics.routing.event_replan import solve_event_replan

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "data/synthetic/catalog.json"
CONTROL_FIXTURE = ROOT / "data/fixtures/yana-carrier-104.json"
EVIDENCE = ROOT / "docs/defense/evidence"
YANA = "yana-food-v2"
INDIGIRKA = "demo-indigirka-coal-v1"
OLD_ISSUE = "gefs-2026092118"
NEW_ISSUE = "gefs-2026092200"
POLICIES = ("critical", "direct_cost", "total_cost")
FOOD = "yana-food-lot-v1"
CALCULATION_FILES = (
    "scripts/verify_defense_plans.py",
    "apps/api/requirements.lock",
    "apps/api/arcticflow/__init__.py",
    "apps/api/arcticflow/db.py",
    "apps/api/arcticflow/api/__init__.py",
    "apps/api/arcticflow/api/carrier.py",
    "apps/api/arcticflow/api/decisions.py",
    "apps/api/arcticflow/api/pilot.py",
)
CALCULATION_PACKAGES = (
    "apps/api/arcticflow/monitoring",
    "packages/contracts",
    "packages/forecast",
    "packages/logistics",
)


def instant(value):
    return datetime.fromisoformat(value)


def readable(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def source_hashes(paths):
    return {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest() for path in sorted(paths)}


def calculation_sources():
    paths = [ROOT / path for path in CALCULATION_FILES]
    for package in CALCULATION_PACKAGES:
        paths.extend((ROOT / package).rglob("*.py"))
    return source_hashes(paths)


def differences(before, after, path=""):
    """Record the exact fields that differ between the dated inputs."""
    if isinstance(before, dict) and isinstance(after, dict) and before.keys() == after.keys():
        return [diff for key in before for diff in differences(before[key], after[key], f"{path}/{key}")]
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        return [diff for i, (a, b) in enumerate(zip(before, after)) for diff in differences(a, b, f"{path}/{i}")]
    return [path] if before != after else []


def freeze_partial_receipt():
    """Run the actual decision, queue, and acceptance on a fresh SQLite journal."""
    actor = "defense-audit"
    occurs = instant("2026-09-24T06:00:00Z")
    published = instant("2026-09-24T06:05:00Z")
    cutoff = instant("2026-09-24T06:10:00Z")
    with TemporaryDirectory() as work, patch.dict("os.environ", {"ARCTICFLOW_SQLITE_PATH": "/:memory:"}):
        from arcticflow.api import carrier

        engine = create_engine(f"sqlite+pysqlite:///{work}/audit.db")
        try:
            ledger.records.metadata.create_all(engine)
            load(CATALOG, engine)
            with patch.object(carrier, "engine", engine):
                event = carrier.register_observation(DEMO_OBSERVATION, actor).id
                initial = carrier.create_snapshot(SnapshotRequest(
                    scenario_id=YANA, as_of=DEMO_OBSERVATION.known_at, event_id=event,
                ), actor)
                run = carrier.create_run(RunRequest(snapshot_id=initial.id), actor)
                decision = carrier.register_decision(DecisionRequest(
                    planning_run_id=run["id"], strategy="critical", reason="Контрольный расчёт для защиты",
                ), actor)

                def capture():
                    snapshot = carrier.create_snapshot(SnapshotRequest(scenario_id=YANA, as_of=cutoff), actor)
                    with engine.connect() as conn:
                        raw = ledger.read_record(conn, "snapshot", snapshot.id)
                        state, _, _ = release_view(conn, YANA, cutoff, snapshot_id=snapshot.id)
                    row = next(item for item in lot_states(state, cutoff) if item.lot_id == FOOD)
                    return EventReplanInput.model_validate(raw["after_input"]), {
                        "snapshot_id": snapshot.id,
                        "accepted_kg": row.accepted_kg,
                        "remaining_kg": row.remaining_kg,
                    }

                before, before_state = capture()
                request = ExecutionRequest(
                    decision_id=decision.id, lot_id=FOOD, accepted_kg=2000,
                    occurred_at=occurs, published_at=published, known_at=cutoff,
                    source_ref="Учебный акт приёмки 2 т для технической проверки",
                )
                act = carrier.register_execution(request, actor)
                assert carrier.register_execution(request, actor)["id"] == act.id
                after, after_state = capture()
                assert (before_state["accepted_kg"], before_state["remaining_kg"]) == (0, 8000)
                assert (after_state["accepted_kg"], after_state["remaining_kg"]) == (2000, 6000)
                return before, after, {
                    "as_of": request.model_dump(mode="json")["known_at"],
                    "decision_id": decision.id,
                    "initial_snapshot_id": initial.id,
                    "planning_run_id": run["id"],
                    "recorded_cost": decision.plan.model_dump(mode="json", include={
                        "strategy", "direct_cost_rub", "shortfall_cost_rub", "total_cost_rub",
                    }),
                    "act_id": act.id,
                    "act": request.model_dump(mode="json"),
                    "before": before_state,
                    "after": after_state,
                }
        finally:
            engine.dispose()


def cases():
    _, published = load_packages(CATALOG)
    yana = Bundle.model_validate(published[YANA]["bundle"])
    indigirka = Bundle.model_validate(published[INDIGIRKA]["bundle"])
    with patch.dict("os.environ", {"ARCTICFLOW_GEFS_PATH": str(ROOT / DEFAULT_ARCHIVE)}):
        def at_depth(depth):
            observation = DEMO_OBSERVATION.model_copy(update={"depth_cm": depth})
            return input_pair(yana, observation.known_at, replay_observation(observation), [])[1]

        control = at_depth(104)
        main = next(trip for trip in control.trips if not trip.reserve).path.legs[0]
        occupied = input_pair(
            yana, control.as_of, replay_observation(DEMO_OBSERVATION), [], reservations={
                main.resources[0]: [Booking(shipment_id="another-contract", start=main.start, end=main.end)],
            },
        )[1]
        lower_priority = control.model_copy(deep=True)
        next(d for d in lower_priority.manifest.demands if d.shipment.lot == FOOD).shipment.priority = 3

        archive = get_operating_archive()
        weather_cutoff = instant("2026-09-22T05:00:00Z")
        weather = []
        for issue in (OLD_ISSUE, NEW_ISSUE):
            rows = [r for r in archive["records"] if r["release_id"] == issue]
            assert len(rows) == 15
            assert max(instant(r["known_at"]) for r in rows) <= weather_cutoff
            with patch("forecast.operating.get_operating_archive", return_value={**archive, "records": rows}):
                weather.append(input_pair(yana, weather_cutoff, None, [])[1])
        assert input_pair(yana, weather_cutoff, None, [])[1].scenarios == weather[1].scenarios

        no_act, received, journals = freeze_partial_receipt()
        before_indigirka = input_pair(indigirka, instant("2026-09-22T00:00:00Z"), None, [])[1]
        after_indigirka = input_pair(indigirka, instant("2026-09-24T00:00:00Z"), None, [])[1]
        return {
            "01-control-104": (None, control),
            "02-stress-93": ("01-control-104", at_depth(93)),
            "03a-weather-previous-issue": (None, weather[0]),
            "03b-weather-new-issue": ("03a-weather-previous-issue", weather[1]),
            "04a-sounding-135": (None, at_depth(135)),
            "04b-sounding-104": ("04a-sounding-135", control),
            "05-booked-vessel": ("01-control-104", occupied),
            "06-indivisible-food": ("01-control-104", control.model_copy(update={"indivisible_lots": [FOOD]})),
            "07-sounding-missing": ("01-control-104", control.model_copy(update={"events": []})),
            "08-lower-food-priority": ("01-control-104", lower_priority),
            "09a-before-act": (None, no_act),
            "09b-after-act": ("09a-before-act", received),
            "10a-indigirka-early": (None, before_indigirka),
            "10b-indigirka-late": ("10a-indigirka-early", after_indigirka),
        }, journals


def overlap(a, b):
    return a.start < b.end and b.start < a.end


def covers(leg, periods):
    boundaries = {leg.start} | {t for period in periods for t in (period.start, period.end) if leg.start < t < leg.end}
    return all(any(p.start <= t < p.end for p in periods) for t in boundaries)


def independent_control(data, actual):
    """Certify the finite 104 cm set with a flat product and exact fractions.

    These assertions fix the scope to the two independent single-leg voyages.
    The verifier consumes only the frozen input. It applies the solver output
    after the independent winners are selected.
    """
    trips = sorted(data.trips, key=lambda t: (t.reserve, t.path.id))
    lots = sorted((d.shipment for d in data.manifest.demands), key=lambda s: (s.priority, s.deadline, s.id))
    fleet = {r.id: r for r in data.fleet}
    assert [len(t.path.legs) for t in trips] == [1, 1]
    legs = [t.path.legs[0] for t in trips]
    resources = [fleet[leg.resources[0]] for leg in legs]
    assert len({r.id for r in resources}) == 2 and all(len(leg.resources) == 1 for leg in legs)
    assert not data.indivisible_lots and not data.locked_moves and not data.independent_reserve
    assert not data.reserve_caps_kg
    assert all(t.allowed_lots is None and not t.per_lot_cap_kg and not t.draft_curves for t in trips)
    assert not any(r.kind == "final" for r in data.receipts)
    assert all(leg.origin == lot.origin and leg.destination == lot.point and leg.end <= lot.deadline
               for leg in legs for lot in lots)
    assert not any(r.measure == "Первые плавучие формы льда" and r.segment in {leg.segment for leg in legs}
                   and any(overlap(r.period, leg) for leg in legs) for r in data.reports)

    timings = []
    observed = []
    for trip, leg, resource in zip(trips, legs, resources):
        approach = leg.start - timedelta(hours=resource.approach_h)
        latest = approach - timedelta(hours=trip.path.mobilize_h)
        assert data.as_of <= latest
        assert resource.node == leg.origin or (resource.approach_to == leg.origin and resource.approach_h > 0)
        assert not resource.requires and not any(overlap(ban, leg) for ban in leg.bans)
        assert not any(b.start < leg.end and approach < b.end for b in resource.bookings)
        assert not any(b.origin or b.destination for b in resource.bookings)
        assert resource.available.start <= approach and leg.end <= resource.available.end
        assert leg.window.start <= leg.start and leg.end <= leg.window.end
        measurements = sorted(
            (e for e in data.events if e.segment == leg.segment and max(e.measured_at, e.known_at) <= data.as_of
             and overlap(e.validity, leg)), key=lambda e: (e.known_at, e.measured_at, e.event_id),
        )
        assert measurements[-1].validity.start <= leg.start and measurements[-1].validity.end >= leg.end
        observed.append(F(str(measurements[-1].depth_cm)))
        timings.append(latest)
    scenarios = [item for item in data.scenarios if item.known_at <= data.as_of]

    def limits(scenario):
        caps = []
        for obs, leg, res, trip in zip(observed, legs, resources, trips):
            conditions = [c for c in scenario.conditions if c.segment == leg.segment
                          and c.known_at <= data.as_of and overlap(c.validity, leg)]
            water = [c for c in conditions if c.depth_cm is not None and c.status != "unknown"]
            wind = [c for c in conditions if c.wind_m_s is not None and c.wind_limit_m_s is not None]
            assert covers(leg, [w.validity for w in wind]) and not any(c.ice_status == "limited" for c in conditions)
            assert all(w.wind_m_s <= w.wind_limit_m_s for w in wind)
            depth = min(obs, *(F(str(c.depth_cm)) for c in water)) if covers(leg, [w.validity for w in water]) else obs
            empty, full = F(str(trip.empty_draft_cm)), F(str(trip.full_draft_cm))
            caps.append(max(F(0), (depth - F(str(leg.margin_m)) * 100 - empty) * res.capacity_kg / (full - empty)))
        return caps

    caps = [limits(scenario) for scenario in scenarios]
    nominal = caps[next(i for i, s in enumerate(scenarios) if s.use_for_dispatch)]
    unit = data.unit_kg
    assert nominal[0] < sum(d.planned_kg for d in data.manifest.demands)  # triggers the reserve
    assert all(data.stock_kg_by_node[lot.lot][lot.origin] == lot.mass_kg for lot in lots)
    raw = [
        [(main, reserve) for main in range(0, lot.mass_kg + 1, unit)
         for reserve in range(0, lot.mass_kg - main + 1, unit)]
        for lot in lots
    ]
    volumes = [F(str(lot.volume_m3)) / lot.mass_kg for lot in lots]
    priorities = sorted({lot.priority for lot in lots})
    weight = sum(s.weight for s in scenarios)
    reject = Counter()
    choices = []
    for grid in product(*raw):
        loads = tuple(map(sum, zip(*grid)))
        if any(mass and lot.cargo not in resource.cargoes
               for lot, line in zip(lots, grid) for mass, resource in zip(line, resources)):
            reject["cargo_compatibility"] += 1
        elif any(load > r.capacity_kg for load, r in zip(loads, resources)):
            reject["resource_mass"] += 1
        elif any(load > limit for load, limit in zip(loads, nominal)):
            reject["draft"] += 1
        elif any(sum(mass * specific for mass, specific in zip(column, volumes)) > F(str(res.capacity_m3))
                 for column, res in zip(zip(*grid), resources)):
            reject["hold_volume"] += 1
        else:
            delivered = [sum(row) for row in grid]
            transport = sum(t.fixed_cost_rub + F(str(t.path.rate_rub_kg)) * load
                            for load, t in zip(loads, trips) if load)
            penalties = []
            for cap in caps:
                delivered_in_future = [sum(kg for kg, load, bound in zip(row, loads, cap) if load <= bound)
                                       for row in grid]
                penalties.append(sum((lot.mass_kg - got) * data.shortfall_rates[lot.priority]
                                     for lot, got in zip(lots, delivered_in_future)))
            risk = F(sum(s.weight * p for s, p in zip(scenarios, penalties)), weight)
            covered = tuple(-sum(kg for kg, lot in zip(delivered, lots) if lot.priority == score) for score in priorities)
            floor = tuple(covered[i] for i, score in enumerate(priorities) if score in data.protected_priorities)
            exposure = sum(trip.path.exposure * load for trip, load in zip(trips, loads))
            arrival = max((leg.end for leg, load in zip(legs, loads) if load), default=data.as_of)
            choices.append((grid, loads, sum(delivered), transport, transport + risk, floor, covered, exposure, arrival))
    lattice = len(raw[0]) * len(raw[1]) * len(raw[2])
    assert sum(reject.values()) + len(choices) == lattice
    assert len(choices) == actual.search.enumerated

    def score(row, strategy):
        grid, _, _, transport, total, floor, covered, exposure, arrival = row
        if strategy == "critical":
            return floor, covered, exposure, total, arrival, grid
        return floor, transport if strategy == "direct_cost" else total, covered, arrival, exposure, grid

    def winning_grid(plan):
        allocation = {(move.path_id, a.lot): a.kg for move in plan.moves for a in move.assignments}
        return tuple(tuple(allocation.get((trip.path.id, lot.lot), 0) for trip in trips) for lot in lots)

    certificate = {}
    critical_choice = min(choices, key=lambda row: score(row, "critical"))
    equal_mass = critical_choice[2]
    assert equal_mass == actual.comparison_volume_kg
    for family, plans, options in [
        ("own", actual.plans, choices),
        ("same_volume", actual.same_volume_plans, [row for row in choices if row[2] == equal_mass]),
    ]:
        assert tuple(plan.strategy for plan in plans) == POLICIES
        certificate[family] = {}
        for plan in plans:
            grid, loads, mass, direct, total, *_ = min(options, key=lambda row: score(row, plan.strategy))
            assert (grid, mass, direct, total) == (winning_grid(plan), plan.delivered_kg, plan.direct_cost_rub, plan.total_cost_rub)
            certificate[family][plan.strategy] = {
                "grid_kg": grid, "loaded_kg": loads, "delivered_kg": mass,
                "direct_rub": int(direct), "total_rub": int(total),
            }
    workbook = StringIO()
    writer = csv.writer(workbook, lineterminator="\n")
    writer.writerow([f"{lot.lot}@{trip.path.id}_kg" for lot in lots for trip in trips]
                    + ["delivered_kg", "direct_rub", "total_rub", "exposure_kg_points"])
    for grid, _, delivered, direct, total, _, _, exposure, _ in choices:
        writer.writerow([amount for row in grid for amount in row] + [delivered, direct, total, exposure])
    return {
        "raw_lattice": lattice,
        "row_domains": [len(row) for row in raw],
        "first_rejection": dict(reject),
        "feasible_matrices": len(choices),
        "matrices_at_same_volume": sum(row[2] == equal_mass for row in choices),
        "unrounded_draft_caps_kg": [str(cap) for cap in nominal],
        "certified": certificate,
        "scope": "Fixed Yana manifest at 104 cm and two dated candidates",
    }, workbook.getvalue().encode()


def summarize(result):
    raw = result.model_dump(mode="json")
    for plan in [raw["baseline"], *raw["plans"], *raw["same_volume_plans"]]:
        for move in [*plan["moves"], *plan["retained_moves"]]:
            move.pop("trip_configuration", None)
    return raw


def artifacts():
    suite, journal = cases()
    inputs = {key: data.model_dump(mode="json") for key, (_, data) in suite.items()}
    for payload in inputs.values():
        payload["revision"] = ledger.digest({k: v for k, v in payload.items() if k != "revision"})

    outputs = {}
    checks = {
        "02-stress-93": "/events/1/depth_cm",
        "03b-weather-new-issue": "/scenarios/",
        "04b-sounding-104": "/events/1/depth_cm",
        "05-booked-vessel": "/fleet/",
        "06-indivisible-food": "/indivisible_lots",
        "07-sounding-missing": "/events",
        "08-lower-food-priority": "/manifest/demands/0/shipment/priority",
    }
    for key, (comparison, _) in suite.items():
        data = EventReplanInput.model_validate(inputs[key])
        delta = [p for p in differences(inputs[comparison], inputs[key]) if p != "/revision"] if comparison else []
        if key in checks:
            assert delta and all(path.startswith(checks[key]) for path in delta), (key, delta)
        result = solve_event_replan(data)
        outputs[key] = {"comparison": comparison, "changed_input_paths": delta,
                        "input_sha256": ledger.digest(inputs[key]), "result": summarize(result)}

    control = EventReplanInput.model_validate(inputs["01-control-104"])
    result = solve_event_replan(control)
    certificate, workbook = independent_control(control, result)
    expected = json.loads(CONTROL_FIXTURE.read_bytes())["plan"]
    assert result.plans[0].model_dump(mode="json", include=set(expected)) == expected

    # The receipt exercise seeds the full catalogue and resolves published carrier profiles.
    sources = [
        *CATALOG.parent.glob("*.json"),
        *(CATALOG.parent / "carrier").glob("*.json"),
        ROOT / DEFAULT_ARCHIVE,
        CONTROL_FIXTURE,
    ]
    code = calculation_sources()
    compressed = BytesIO()
    with gzip.GzipFile(filename="", fileobj=compressed, mode="wb", mtime=0) as archive:
        archive.write(readable(inputs))
    return {
        "plans-inputs.json.gz": compressed.getvalue(),
        "plans-experiments.json": readable({
            "calculation_sha256": sha256(readable(code)).hexdigest(),
            "calculation_sources_sha256": code,
            "source_sha256": source_hashes(sources),
            "experiments": outputs,
            "execution_case": journal,
            "certificate": certificate,
        }),
        "plans-control-matrices.csv": workbook,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare regenerated artifacts without overwriting them")
    parser.add_argument("--output", type=Path, default=EVIDENCE)
    args = parser.parse_args()
    if not args.check:
        args.output.mkdir(parents=True, exist_ok=True)
    for name, value in artifacts().items():
        target = args.output / name
        if args.check:
            if target.read_bytes() != value:
                raise RuntimeError(f"Evidence is out of date: {target}")
        else:
            target.write_bytes(value)
        print(f"{target}: {len(value)} bytes")


if __name__ == "__main__":
    main()
