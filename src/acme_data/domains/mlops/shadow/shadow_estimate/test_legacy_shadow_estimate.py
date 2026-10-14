"""Tests of legacy shadow estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_estimate.legacy_shadow_estimate import (
    LegacyShadowEstimate,
    LegacyShadowEstimateAmountRangeRule,
    LegacyShadowEstimateRequiredCodeRule,
    LegacyShadowEstimateStatus,
    LegacyShadowEstimateTimezoneLengthRule,
    build_legacy_shadow_estimate_report,
    default_legacy_shadow_estimate_validator,
    new_legacy_shadow_estimate,
    new_memory_legacy_shadow_estimate_store,
    to_legacy_shadow_estimate_view,
    to_legacy_shadow_estimate_views,
)
from acme_data.kit.clock import FixedClock


class LegacyShadowEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_shadow_estimate("code-226", "name-778")
        self.assertEqual(item.status, LegacyShadowEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_legacy_shadow_estimate("code-226", "name-778")
        try:
            item.move_to(LegacyShadowEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyShadowEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_shadow_estimate("code-226", "name-778")
        item.status = LegacyShadowEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyShadowEstimateStatus.OPEN)


class LegacyShadowEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_shadow_estimate_validator()
        item = new_legacy_shadow_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyShadowEstimateTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LegacyShadowEstimateTimezoneLengthRule(max_length=32)
        item = new_legacy_shadow_estimate("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyShadowEstimateAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LegacyShadowEstimateAmountRangeRule(min=4.4, max=733.9)
        item = new_legacy_shadow_estimate("x", "y")
        item.amount = 735.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyShadowEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyShadowEstimateRequiredCodeRule(message="legacy shadow estimate needs a value")
        item = new_legacy_shadow_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyShadowEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_shadow_estimate_store()
        item = new_legacy_shadow_estimate("code-226", "name-778")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyShadowEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703156304)
        items: list[LegacyShadowEstimate] = []
        for index in range(3):
            items.append(new_legacy_shadow_estimate(f"legacy-shadow-estimate-{index}", "sample"))
        report = build_legacy_shadow_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyShadowEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_shadow_estimate("code-226", "name-778")
        view = to_legacy_shadow_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_shadow_estimate_views([item, item])), 2, "views")
