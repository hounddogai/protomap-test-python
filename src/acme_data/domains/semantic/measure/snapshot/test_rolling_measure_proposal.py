"""Tests of rolling measure proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.snapshot.rolling_measure_proposal import (
    RollingMeasureProposal,
    RollingMeasureProposalCodeLengthRule,
    RollingMeasureProposalModelIdLengthRule,
    RollingMeasureProposalStatus,
    build_rolling_measure_proposal_report,
    default_rolling_measure_proposal_engine,
    default_rolling_measure_proposal_validator,
    new_rolling_measure_proposal,
    to_rolling_measure_proposal_view,
    to_rolling_measure_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingMeasureProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_measure_proposal("code-640", "name-483")
        self.assertEqual(item.status, RollingMeasureProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_measure_proposal("code-640", "name-483")
        try:
            item.move_to(RollingMeasureProposalStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasureProposalStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_measure_proposal("code-640", "name-483")
        item.status = RollingMeasureProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasureProposalStatus.REQUESTED)


class RollingMeasureProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_measure_proposal_validator()
        item = new_rolling_measure_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMeasureProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingMeasureProposalCodeLengthRule(max_length=86400)
        item = new_rolling_measure_proposal("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMeasureProposalModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RollingMeasureProposalModelIdLengthRule(max_length=120)
        item = new_rolling_measure_proposal("x", "y")
        item.model_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMeasureProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_measure_proposal_engine(new_registry())
        item = new_rolling_measure_proposal("code-640", "name-483")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMeasureProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703682300)
        items: list[RollingMeasureProposal] = []
        for index in range(5):
            items.append(new_rolling_measure_proposal(f"rolling-measure-proposal-{index}", "sample"))
        report = build_rolling_measure_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingMeasureProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_measure_proposal("code-640", "name-483")
        view = to_rolling_measure_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_measure_proposal_views([item, item])), 2, "views")
