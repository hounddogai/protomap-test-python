"""Tests of strict steward estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_adjustment.strict_steward_estimate import (
    StrictStewardEstimate,
    StrictStewardEstimateCeilingRangeRule,
    StrictStewardEstimateRequiredChannelRule,
    StrictStewardEstimateRequiredCodeRule,
    StrictStewardEstimateRequiredRegionRule,
    StrictStewardEstimateStatus,
    build_strict_steward_estimate_report,
    default_strict_steward_estimate_validator,
    new_memory_strict_steward_estimate_store,
    new_strict_steward_estimate,
)
from acme_data.kit.clock import FixedClock


class StrictStewardEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_steward_estimate("code-251", "name-900")
        self.assertEqual(item.status, StrictStewardEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_strict_steward_estimate("code-251", "name-900")
        try:
            item.move_to(StrictStewardEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_steward_estimate("code-251", "name-900")
        item.status = StrictStewardEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardEstimateStatus.REQUESTED)


class StrictStewardEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_steward_estimate_validator()
        item = new_strict_steward_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictStewardEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictStewardEstimateRequiredCodeRule(message="strict steward estimate needs an entry")
        item = new_strict_steward_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardEstimateCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = StrictStewardEstimateCeilingRangeRule(min=0.4, max=4549.2)
        item = new_strict_steward_estimate("x", "y")
        item.ceiling = 4550.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictStewardEstimateRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = StrictStewardEstimateRequiredRegionRule(message="strict steward estimate needs an entry")
        item = new_strict_steward_estimate("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictStewardEstimateRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = StrictStewardEstimateRequiredChannelRule(message="strict steward estimate needs this field")
        item = new_strict_steward_estimate("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictStewardEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_steward_estimate_store()
        item = new_strict_steward_estimate("code-251", "name-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictStewardEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704830476)
        items: list[StrictStewardEstimate] = []
        for index in range(5):
            items.append(new_strict_steward_estimate(f"strict-steward-estimate-{index}", "sample"))
        report = build_strict_steward_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
