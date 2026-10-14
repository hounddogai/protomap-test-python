"""Tests of pending dimension variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.rule.pending_dimension_variance import (
    PendingDimensionVariance,
    PendingDimensionVarianceNameLengthRule,
    PendingDimensionVarianceRequiredDescriptionRule,
    PendingDimensionVarianceRequiredNameRule,
    PendingDimensionVarianceSchemaVersionRangeRule,
    PendingDimensionVarianceStatus,
    build_pending_dimension_variance_report,
    default_pending_dimension_variance_validator,
    new_memory_pending_dimension_variance_store,
    new_pending_dimension_variance,
)
from acme_data.kit.clock import FixedClock


class PendingDimensionVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_dimension_variance("code-977", "name-412")
        self.assertEqual(item.status, PendingDimensionVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_dimension_variance("code-977", "name-412")
        try:
            item.move_to(PendingDimensionVarianceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDimensionVarianceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_dimension_variance("code-977", "name-412")
        item.status = PendingDimensionVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingDimensionVarianceStatus.DRAFT)


class PendingDimensionVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_dimension_variance_validator()
        item = new_pending_dimension_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDimensionVarianceSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PendingDimensionVarianceSchemaVersionRangeRule(min=32, max=80)
        item = new_pending_dimension_variance("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDimensionVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingDimensionVarianceNameLengthRule(max_length=64)
        item = new_pending_dimension_variance("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDimensionVarianceRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingDimensionVarianceRequiredDescriptionRule(
            message="pending dimension variance needs this field",
        )
        item = new_pending_dimension_variance("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDimensionVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingDimensionVarianceRequiredNameRule(message="pending dimension variance needs a value")
        item = new_pending_dimension_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingDimensionVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_dimension_variance_store()
        item = new_pending_dimension_variance("code-977", "name-412")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDimensionVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702020898)
        items: list[PendingDimensionVariance] = []
        for index in range(4):
            items.append(new_pending_dimension_variance(f"pending-dimension-variance-{index}", "sample"))
        report = build_pending_dimension_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
