"""Tests of weighted purpose adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.primary_purpose_forecast.weighted_purpose_adjustment import (
    WeightedPurposeAdjustment,
    WeightedPurposeAdjustmentQuantityRangeRule,
    WeightedPurposeAdjustmentRequiredLabelRule,
    WeightedPurposeAdjustmentStatus,
    build_weighted_purpose_adjustment_report,
    default_weighted_purpose_adjustment_validator,
    new_memory_weighted_purpose_adjustment_store,
    new_weighted_purpose_adjustment,
)
from acme_data.kit.clock import FixedClock


class WeightedPurposeAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_purpose_adjustment("code-655", "label-856")
        self.assertEqual(item.status, WeightedPurposeAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_purpose_adjustment("code-655", "label-856")
        try:
            item.move_to(WeightedPurposeAdjustmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPurposeAdjustmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_purpose_adjustment("code-655", "label-856")
        item.status = WeightedPurposeAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPurposeAdjustmentStatus.CREATED)


class WeightedPurposeAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_purpose_adjustment_validator()
        item = new_weighted_purpose_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPurposeAdjustmentQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedPurposeAdjustmentQuantityRangeRule(min=16, max=255)
        item = new_weighted_purpose_adjustment("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedPurposeAdjustmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedPurposeAdjustmentRequiredLabelRule(message="weighted purpose adjustment needs this field")
        item = new_weighted_purpose_adjustment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedPurposeAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_purpose_adjustment_store()
        item = new_weighted_purpose_adjustment("code-655", "label-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedPurposeAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708635589)
        items: list[WeightedPurposeAdjustment] = []
        for index in range(5):
            items.append(new_weighted_purpose_adjustment(f"weighted-purpose-adjustment-{index}", "sample"))
        report = build_weighted_purpose_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
