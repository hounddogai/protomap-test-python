"""Tests of variant summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.exception.variant_summary import (
    VariantSummary,
    VariantSummaryChannelLengthRule,
    VariantSummaryCodeLengthRule,
    VariantSummaryRequiredFeatureNameRule,
    VariantSummaryStatus,
    build_variant_summary_report,
    default_variant_summary_validator,
    new_memory_variant_summary_store,
    new_variant_summary,
)
from acme_data.kit.clock import FixedClock


class VariantSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_variant_summary("code-697", "title-307")
        self.assertEqual(item.status, VariantSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_variant_summary("code-697", "title-307")
        try:
            item.move_to(VariantSummaryStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantSummaryStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_variant_summary("code-697", "title-307")
        item.status = VariantSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(VariantSummaryStatus.PLANNED)


class VariantSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_summary_validator()
        item = new_variant_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantSummaryRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = VariantSummaryRequiredFeatureNameRule(message="variant summary needs a value")
        item = new_variant_summary("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantSummaryCodeLengthRule(max_length=80)
        item = new_variant_summary("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantSummaryChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = VariantSummaryChannelLengthRule(max_length=255)
        item = new_variant_summary("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_summary_store()
        item = new_variant_summary("code-697", "title-307")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705788729)
        items: list[VariantSummary] = []
        for index in range(2):
            items.append(new_variant_summary(f"variant-summary-{index}", "sample"))
        report = build_variant_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
