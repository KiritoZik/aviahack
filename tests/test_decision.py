"""Run from the root with PYTHONPATH=apps/api:packages python -m unittest discover -s tests."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from arcticflow.monitoring.snapshot import snapshot
from contracts.decision import Bundle, Evidence, Outcome, Period
from forecast.ice import FIRST_FLOATING_ICE
from logistics.evaluation.replay import compare
from logistics.routing.paths import assess
from pydantic import TypeAdapter

ROOT = Path(__file__).resolve().parents[1]
SID = "demo-indigirka-coal-v1"
DATA = ROOT / "data" / "synthetic"
EARLY = datetime(2026, 9, 22, tzinfo=UTC)
LATE = EARLY + timedelta(days=2)


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.bundle = Bundle.model_validate_json((DATA / f"{SID}.json").read_bytes())

    def view(self, when=EARLY, point="belaya-gora", cargo="coal"):
        return snapshot(self.bundle, when, point, cargo)

    def test_hand_calculation_and_fixture(self):
        view = self.view()
        self.assertEqual(
            (
                view.totals.season_kg,
                view.totals.due_kg,
                view.totals.accepted_kg,
                view.totals.gap_kg,
                view.totals.remaining_kg,
            ),
            (120000, 40000, 30000, 10000, 90000),
        )
        self.assertEqual(
            (view.risk.expected_kg, view.risk.shortfall_kg), (80000, 40000)
        )
        self.assertEqual(view.risk.baseline.kg, 50000)
        self.assertEqual(view.risk.options[0].volume_m3, 50)
        self.assertEqual(view.risk.strategies[0].total_cost_rub, 300000)
        self.assertEqual(
            view.model_dump(mode="json"),
            json.loads((ROOT / "data/fixtures/decision-early.json").read_text()),
        )

    def test_plan_and_acts_as_of(self):
        self.assertEqual(len(self.view().receipts), 2)
        transfer = next(r for r in self.bundle.receipts if r.kind == "transfer")
        transfer.kind = "final"
        self.assertEqual(self.view().totals.accepted_kg, 30000)
        transfer.kind = "transfer"
        late = self.view(LATE)
        self.assertEqual(
            (late.totals.accepted_kg, late.totals.gap_kg, late.totals.plan_version),
            (40000, 0, "demo-may"),
        )
        self.bundle.receipts[0].occurred_at = LATE
        self.bundle.receipts[1].occurred_at = LATE
        self.assertEqual(self.view().totals.accepted_kg, 0)
        self.assertEqual(
            self.view(datetime(2026, 11, 6, tzinfo=UTC)).totals.plan_version,
            "demo-nov",
        )

    def test_filters_and_unknown(self):
        other = self.view(point="chokurdakh")
        self.assertEqual(
            (other.totals.due_kg, other.totals.accepted_kg, other.totals.gap_kg),
            (12000, 7000, 5000),
        )
        self.assertTrue(all(r.point == "chokurdakh" for r in other.receipts))
        self.assertIsNone(other.risk)
        self.assertEqual(other.evidence, [])
        self.assertEqual(
            self.view(point="chokurdakh", cargo="oil").totals.accepted_kg, 0
        )
        self.assertIsNone(self.view(cargo="oil").totals.accepted_kg)
        with self.assertRaises(ValueError):
            self.view(point="typo")

    def test_volume_booking_and_depth(self):
        options = {o.id: o for o in self.view().risk.options}
        self.assertEqual(
            (options["compact"].kg, options["compact"].remaining_request_kg),
            (36000, 4000),
        )
        self.assertEqual(options["busy"].status, "excluded")
        self.assertTrue(any("занят" in r for r in options["busy"].reasons))
        self.assertEqual(options["unsurveyed"].status, "conditional")
        self.assertTrue(any("глубин" in r for r in options["unsurveyed"].reasons))

    def test_deadline_and_identical_strategy_volume(self):
        early, late = self.view().risk, self.view(LATE).risk
        self.assertEqual((early.slack_h, late.slack_h), (22, -26))
        self.assertNotIn("timing_basis", early.model_dump())
        self.assertEqual(late.timing_basis, "expired_schedule")
        self.assertEqual(late.expected_kg, 80000)
        self.assertEqual(late.status, "no_solution")
        self.assertEqual(late.strategies, [])
        self.assertEqual(len(early.strategies), 3)
        self.assertTrue(
            all(
                (s.path_id, s.deadline_kg, s.remaining_kg) == ("lighter", 120000, 0)
                for s in early.strategies
            )
        )

    def test_expired_schedule_only_checks_conditions_at_the_requested_cutoff(self):
        lighter = self.bundle.shipment.alternatives[0]
        self.bundle.shipment.alternatives = [lighter]
        leg = lighter.legs[-1]
        self.bundle.evidence.append(Evidence(
            kind="forecast", segment=leg.segment, measure=FIRST_FLOATING_ICE,
            unit="категория", value="ледовый допуск требует подтверждения",
            issued_at=LATE, known_at=LATE, period=Period(start=leg.start, end=leg.end),
            source_ref="late-ice-forecast", quality="Учебный выпуск",
        ))

        earlier = self.view(LATE - timedelta(seconds=1)).risk
        self.assertEqual(earlier.timing_basis, "expired_schedule")
        self.assertNotIn("late-ice-forecast", earlier.source_refs)

        with patch("logistics.risks.decision.assess", wraps=assess) as assessment:
            current = self.view(LATE).risk
        self.assertTrue(all(call.args[3] == LATE for call in assessment.call_args_list))
        self.assertIn("late-ice-forecast", current.source_refs)
        self.assertIsNone(current.latest_start)
        self.assertIsNone(current.slack_h)
        self.assertNotIn("timing_basis", current.model_dump())

    def test_partial_and_unknown_only(self):
        s = self.bundle.shipment
        s.alternatives = [s.alternatives[1]]
        self.assertEqual(self.view().risk.strategies[0].remaining_kg, 4000)
        s.alternatives[0].legs[-1].depth_m = None
        self.assertEqual(self.view().risk.status, "conditional")
        self.assertEqual(self.view().risk.strategies, [])
        s.baseline.legs[-1].depth_m = None
        self.assertIsNone(self.view().risk.expected_kg)

    def test_prohibition_during_leg_and_end_of_window(self):
        leg = self.bundle.shipment.alternatives[0].legs[-1]
        leg.bans = [
            Period(
                start=leg.end - timedelta(minutes=1), end=leg.end + timedelta(days=1)
            )
        ]
        self.assertEqual(self.view().risk.options[0].kg, 0)
        leg.bans = [Period(start=leg.end, end=leg.end + timedelta(hours=1))]
        self.assertEqual(self.view().risk.options[0].kg, 40000)
        leg.window.end = leg.end - timedelta(seconds=1)
        self.assertEqual(self.view().risk.options[0].status, "excluded")

    def test_tug_draft_approach_transfer_and_cargo(self):
        route = self.bundle.shipment.alternatives[0]
        route.legs[-1].resources.remove("demo-tug")
        self.assertEqual(self.view().risk.options[0].status, "excluded")
        route.legs[-1].resources.append("demo-tug")
        route.legs[-1].draft_m = 2
        self.assertEqual(self.view().risk.options[0].status, "excluded")
        route.legs[-1].draft_m = 1
        route.legs[1].transfer_kg_h = 5000
        self.assertEqual(self.view().risk.options[0].kg, 20000)
        self.bundle.resources[1].node = "elsewhere"
        self.bundle.resources[1].approach_to = "elsewhere"
        self.assertEqual(self.view().risk.options[0].status, "excluded")
        self.bundle.resources[1].node = route.legs[0].origin
        self.bundle.resources[1].cargoes = []
        self.assertEqual(self.view().risk.options[0].status, "excluded")

    def test_ties_use_score_rate_and_final_acceptance(self):
        from copy import deepcopy

        s = self.bundle.shipment
        safe = deepcopy(s.alternatives[0])
        safe.id = "safe"
        safe.exposure = 0
        safe.rate_rub_kg = 10
        cheap = deepcopy(safe)
        cheap.id = "cheap"
        cheap.exposure = 3
        cheap.rate_rub_kg = 1
        cheap.legs[-1].end = s.deadline
        quick = deepcopy(safe)
        quick.id = "quick"
        quick.exposure = 2
        quick.rate_rub_kg = 3
        s.alternatives = [safe, cheap, quick]
        self.assertEqual(
            [x.path_id for x in self.view().risk.strategies], ["safe", "cheap", "quick"]
        )

    def test_later_evidence_and_reproducibility(self):
        before = self.bundle.model_dump_json()
        self.bundle.evidence[0].known_at = LATE
        view = self.view()
        self.assertEqual(len(view.evidence), 1)
        evidence = TypeAdapter(list[Outcome]).validate_json((DATA / f"{SID}.outcomes.json").read_bytes())
        result = compare(view, evidence)
        self.assertEqual(result.baseline_kg, 80000)
        self.assertEqual(len(result.later), 2)
        self.assertNotIn("7870", view.model_dump_json())
        self.assertEqual(view, self.view())
        self.bundle.evidence[0].known_at = (
            Bundle.model_validate_json(before).evidence[0].known_at
        )
        self.assertEqual(before, self.bundle.model_dump_json())

    def test_passage_reports_match_segment_and_time(self):
        original = self.view()
        self.assertEqual(len(original.evidence), 2)
        self.assertEqual(original.risk.source_refs, [])

        # A forecast on the alternate channel has full or partial temporal coverage.
        # Its qualitative ice signal cannot supply the missing depth.
        alternate = next(p for p in self.bundle.shipment.alternatives if p.id == "unsurveyed")
        leg = alternate.legs[-1]
        report = self.bundle.evidence[1]
        report.segment = leg.segment
        report.period = Period(start=leg.start, end=leg.end)
        covered = self.view().risk
        self.assertEqual(covered.source_refs, [report.source_ref])
        self.assertIn(leg.segment, covered.basis)
        self.assertIn("весь переход", covered.basis)
        option = next(p for p in covered.options if p.id == alternate.id)
        self.assertEqual(option.status, "conditional")
        self.assertEqual(covered.strategies, original.risk.strategies)

        hour = timedelta(hours=1)
        report.period = Period(start=leg.end - hour, end=leg.end + hour)
        self.assertIn("часть перехода", self.view().risk.basis)
        for start, end in [(leg.start - hour, leg.start), (leg.end, leg.end + hour)]:
            with self.subTest(start=start):
                report.period = Period(start=start, end=end)
                self.assertEqual(self.view().risk.source_refs, [])

        report.period = Period(start=leg.start, end=leg.end)
        report.segment += "-upstream"
        self.assertEqual(self.view().risk.source_refs, [])
        report.segment = leg.segment
        for field in ("issued_at", "known_at"):
            with self.subTest(field=field):
                original_time = getattr(report, field)
                setattr(report, field, EARLY + hour)
                self.assertEqual(self.view().risk.source_refs, [])
                setattr(report, field, original_time)
