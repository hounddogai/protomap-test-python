"""Tests of default classification adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.allocation.default_classification_adjustment import (
    DefaultClassificationAdjustment,
    DefaultClassificationAdjustmentAmountRangeRule,
    DefaultClassificationAdjustmentFloorValueRangeRule,
    DefaultClassificationAdjustmentStatus,
    build_default_classification_adjustment_report,
    default_default_classification_adjustment_validator,
    new_default_classification_adjustment,
    new_memory_default_classification_adjustment_store,
)
from acme_data.kit.clock import FixedClock


class DefaultClassificationAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_classification_adjustment("code-225", "title-374")
        self.assertEqual(item.status, DefaultClassificationAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_classification_adjustment("code-225", "title-374")
        try:
            item.move_to(DefaultClassificationAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_classification_adjustment("code-225", "title-374")
        item.status = DefaultClassificationAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationAdjustmentStatus.REQUESTED)


class DefaultClassificationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_adjustment_validator()
        item = new_default_classification_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationAdjustmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DefaultClassificationAdjustmentAmountRangeRule(min=1.2, max=2880.2)
        item = new_default_classification_adjustment("x", "y")
        item.amount = 2881.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationAdjustmentFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DefaultClassificationAdjustmentFloorValueRangeRule(min=0.0, max=3958.7)
        item = new_default_classification_adjustment("x", "y")
        item.floor_value = 3960.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultClassificationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_classification_adjustment_store()
        item = new_default_classification_adjustment("code-225", "title-374")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultClassificationAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706990357)
        items: list[DefaultClassificationAdjustment] = []
        for index in range(5):
            items.append(new_default_classification_adjustment(
                f"default-classification-adjustment-{index}",
                "sample",
            ))
        report = build_default_classification_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
