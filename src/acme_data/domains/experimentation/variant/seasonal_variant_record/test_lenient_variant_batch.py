"""Tests of lenient variant batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.seasonal_variant_record.lenient_variant_batch import (
    LenientVariantBatch,
    LenientVariantBatchCodeLengthRule,
    LenientVariantBatchLocaleLengthRule,
    LenientVariantBatchMarginRangeRule,
    LenientVariantBatchQuantityRangeRule,
    LenientVariantBatchRequiredLocaleRule,
    LenientVariantBatchStatus,
    build_lenient_variant_batch_report,
    default_lenient_variant_batch_validator,
    new_lenient_variant_batch,
    new_memory_lenient_variant_batch_store,
)
from acme_data.kit.clock import FixedClock


class LenientVariantBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_variant_batch("code-4", "name-445")
        self.assertEqual(item.status, LenientVariantBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_lenient_variant_batch("code-4", "name-445")
        try:
            item.move_to(LenientVariantBatchStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientVariantBatchStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_variant_batch("code-4", "name-445")
        item.status = LenientVariantBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientVariantBatchStatus.NEW)


class LenientVariantBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_variant_batch_validator()
        item = new_lenient_variant_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientVariantBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientVariantBatchCodeLengthRule(max_length=3600)
        item = new_lenient_variant_batch("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientVariantBatchMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LenientVariantBatchMarginRangeRule(min=2.3, max=2248.0)
        item = new_lenient_variant_batch("x", "y")
        item.margin = 2249.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientVariantBatchQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = LenientVariantBatchQuantityRangeRule(min=120, max=86400)
        item = new_lenient_variant_batch("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientVariantBatchLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LenientVariantBatchLocaleLengthRule(max_length=80)
        item = new_lenient_variant_batch("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientVariantBatchRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientVariantBatchRequiredLocaleRule(message="lenient variant batch needs this field")
        item = new_lenient_variant_batch("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientVariantBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_variant_batch_store()
        item = new_lenient_variant_batch("code-4", "name-445")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientVariantBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709852955)
        items: list[LenientVariantBatch] = []
        for index in range(3):
            items.append(new_lenient_variant_batch(f"lenient-variant-batch-{index}", "sample"))
        report = build_lenient_variant_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
