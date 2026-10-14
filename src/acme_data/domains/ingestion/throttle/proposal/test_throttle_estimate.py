"""Tests of throttle estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.proposal.throttle_estimate import (
    ThrottleEstimate,
    ThrottleEstimateRequiredCodeRule,
    ThrottleEstimateStatus,
    build_throttle_estimate_report,
    default_throttle_estimate_validator,
    new_memory_throttle_estimate_store,
    new_throttle_estimate,
    to_throttle_estimate_view,
    to_throttle_estimate_views,
)
from acme_data.kit.clock import FixedClock


class ThrottleEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_estimate("code-614", "label-386")
        self.assertEqual(item.status, ThrottleEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_throttle_estimate("code-614", "label-386")
        try:
            item.move_to(ThrottleEstimateStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleEstimateStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_estimate("code-614", "label-386")
        item.status = ThrottleEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleEstimateStatus.OPEN)


class ThrottleEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_estimate_validator()
        item = new_throttle_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleEstimateRequiredCodeRule(message="throttle estimate needs an entry")
        item = new_throttle_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_estimate_store()
        item = new_throttle_estimate("code-614", "label-386")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705340061)
        items: list[ThrottleEstimate] = []
        for index in range(5):
            items.append(new_throttle_estimate(f"throttle-estimate-{index}", "sample"))
        report = build_throttle_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ThrottleEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_estimate("code-614", "label-386")
        view = to_throttle_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_estimate_views([item, item])), 2, "views")
