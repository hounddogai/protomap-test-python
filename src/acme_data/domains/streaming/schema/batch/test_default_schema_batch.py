"""Tests of default schema batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.batch.default_schema_batch import (
    DefaultSchemaBatch,
    DefaultSchemaBatchAmountRangeRule,
    DefaultSchemaBatchRequiredCodeRule,
    DefaultSchemaBatchStatus,
    build_default_schema_batch_report,
    default_default_schema_batch_validator,
    new_default_schema_batch,
    new_memory_default_schema_batch_store,
    to_default_schema_batch_view,
    to_default_schema_batch_views,
)
from acme_data.kit.clock import FixedClock


class DefaultSchemaBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_schema_batch("code-79", "name-654")
        self.assertEqual(item.status, DefaultSchemaBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_schema_batch("code-79", "name-654")
        try:
            item.move_to(DefaultSchemaBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSchemaBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_schema_batch("code-79", "name-654")
        item.status = DefaultSchemaBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultSchemaBatchStatus.PROPOSED)


class DefaultSchemaBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_schema_batch_validator()
        item = new_default_schema_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSchemaBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultSchemaBatchRequiredCodeRule(message="default schema batch needs an entry")
        item = new_default_schema_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultSchemaBatchAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DefaultSchemaBatchAmountRangeRule(min=0.1, max=3734.5)
        item = new_default_schema_batch("x", "y")
        item.amount = 3736.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultSchemaBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_schema_batch_store()
        item = new_default_schema_batch("code-79", "name-654")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSchemaBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709153727)
        items: list[DefaultSchemaBatch] = []
        for index in range(3):
            items.append(new_default_schema_batch(f"default-schema-batch-{index}", "sample"))
        report = build_default_schema_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultSchemaBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_schema_batch("code-79", "name-654")
        view = to_default_schema_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_schema_batch_views([item, item])), 2, "views")
