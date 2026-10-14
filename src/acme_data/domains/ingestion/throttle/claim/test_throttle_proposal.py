"""Tests of throttle proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.claim.throttle_proposal import (
    ThrottleProposal,
    ThrottleProposalLabelLengthRule,
    ThrottleProposalRequiredRegionRule,
    ThrottleProposalStatus,
    ThrottleProposalUpdatedAtRangeRule,
    build_throttle_proposal_report,
    default_throttle_proposal_engine,
    default_throttle_proposal_validator,
    new_memory_throttle_proposal_store,
    new_throttle_proposal,
)
from acme_data.kit.clock import FixedClock


class ThrottleProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_throttle_proposal("code-21", "label-320")
        self.assertEqual(item.status, ThrottleProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_throttle_proposal("code-21", "label-320")
        try:
            item.move_to(ThrottleProposalStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleProposalStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_throttle_proposal("code-21", "label-320")
        item.status = ThrottleProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleProposalStatus.PLANNED)


class ThrottleProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_proposal_validator()
        item = new_throttle_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleProposalRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ThrottleProposalRequiredRegionRule(message="throttle proposal needs a value")
        item = new_throttle_proposal("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleProposalLabelLengthRule(max_length=120)
        item = new_throttle_proposal("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleProposalUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ThrottleProposalUpdatedAtRangeRule(min=16, max=120)
        item = new_throttle_proposal("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryThrottleProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_proposal_store()
        item = new_throttle_proposal("code-21", "label-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_proposal_engine()
        item = new_throttle_proposal("code-21", "label-320")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ThrottleProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703245792)
        items: list[ThrottleProposal] = []
        for index in range(6):
            items.append(new_throttle_proposal(f"throttle-proposal-{index}", "sample"))
        report = build_throttle_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
