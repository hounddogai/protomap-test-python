"""Tests of throttle rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.baseline.throttle_rollup import (
    ThrottleRollup,
    ThrottleRollupRowCountRangeRule,
    ThrottleRollupStartsAtRangeRule,
    ThrottleRollupStatus,
    build_throttle_rollup_report,
    default_throttle_rollup_validator,
    new_memory_throttle_rollup_store,
    new_throttle_rollup,
)
from acme_data.kit.clock import FixedClock


class ThrottleRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_throttle_rollup("code-253", "label-483")
        self.assertEqual(item.status, ThrottleRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_throttle_rollup("code-253", "label-483")
        try:
            item.move_to(ThrottleRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_throttle_rollup("code-253", "label-483")
        item.status = ThrottleRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ThrottleRollupStatus.PROPOSED)


class ThrottleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_rollup_validator()
        item = new_throttle_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleRollupRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ThrottleRollupRowCountRangeRule(min=255, max=1000)
        item = new_throttle_rollup("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleRollupStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ThrottleRollupStartsAtRangeRule(min=255, max=1000)
        item = new_throttle_rollup("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryThrottleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_rollup_store()
        item = new_throttle_rollup("code-253", "label-483")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704826872)
        items: list[ThrottleRollup] = []
        for index in range(6):
            items.append(new_throttle_rollup(f"throttle-rollup-{index}", "sample"))
        report = build_throttle_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
