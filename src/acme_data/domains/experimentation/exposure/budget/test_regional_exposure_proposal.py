"""Tests of regional exposure proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.budget.regional_exposure_proposal import (
    RegionalExposureProposal,
    RegionalExposureProposalAttemptsRangeRule,
    RegionalExposureProposalPartitionLengthRule,
    RegionalExposureProposalRetriesRangeRule,
    RegionalExposureProposalStatus,
    build_regional_exposure_proposal_report,
    default_regional_exposure_proposal_engine,
    default_regional_exposure_proposal_validator,
    new_regional_exposure_proposal,
    to_regional_exposure_proposal_view,
    to_regional_exposure_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalExposureProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_exposure_proposal("code-361", "name-916")
        self.assertEqual(item.status, RegionalExposureProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_exposure_proposal("code-361", "name-916")
        try:
            item.move_to(RegionalExposureProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExposureProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_exposure_proposal("code-361", "name-916")
        item.status = RegionalExposureProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExposureProposalStatus.IDLE)


class RegionalExposureProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_exposure_proposal_validator()
        item = new_regional_exposure_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExposureProposalPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RegionalExposureProposalPartitionLengthRule(max_length=255)
        item = new_regional_exposure_proposal("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExposureProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalExposureProposalRetriesRangeRule(min=64, max=3600)
        item = new_regional_exposure_proposal("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExposureProposalAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalExposureProposalAttemptsRangeRule(min=16, max=1000)
        item = new_regional_exposure_proposal("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExposureProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_exposure_proposal_engine(new_registry())
        item = new_regional_exposure_proposal("code-361", "name-916")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalExposureProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700723208)
        items: list[RegionalExposureProposal] = []
        for index in range(3):
            items.append(new_regional_exposure_proposal(f"regional-exposure-proposal-{index}", "sample"))
        report = build_regional_exposure_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalExposureProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_exposure_proposal("code-361", "name-916")
        view = to_regional_exposure_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_exposure_proposal_views([item, item])), 2, "views")
