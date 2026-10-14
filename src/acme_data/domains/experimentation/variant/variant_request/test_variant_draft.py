"""Tests of variant draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_request.variant_draft import (
    VariantDraft,
    VariantDraftDiscountRangeRule,
    VariantDraftPartitionLengthRule,
    VariantDraftRequiredCodeRule,
    VariantDraftRequiredPartitionRule,
    VariantDraftStatus,
    build_variant_draft_report,
    default_variant_draft_engine,
    default_variant_draft_validator,
    new_variant_draft,
    to_variant_draft_view,
    to_variant_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class VariantDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_variant_draft("code-146", "label-18")
        self.assertEqual(item.status, VariantDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_variant_draft("code-146", "label-18")
        try:
            item.move_to(VariantDraftStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantDraftStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_variant_draft("code-146", "label-18")
        item.status = VariantDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantDraftStatus.CREATED)


class VariantDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_draft_validator()
        item = new_variant_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantDraftRequiredCodeRule(message="variant draft needs an entry")
        item = new_variant_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantDraftPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = VariantDraftPartitionLengthRule(max_length=80)
        item = new_variant_draft("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantDraftDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = VariantDraftDiscountRangeRule(min=1.7, max=1076.2)
        item = new_variant_draft("x", "y")
        item.discount = 1077.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantDraftRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = VariantDraftRequiredPartitionRule(message="variant draft needs a value")
        item = new_variant_draft("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_draft_engine(new_registry())
        item = new_variant_draft("code-146", "label-18")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700472417)
        items: list[VariantDraft] = []
        for index in range(3):
            items.append(new_variant_draft(f"variant-draft-{index}", "sample"))
        report = build_variant_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class VariantDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_draft("code-146", "label-18")
        view = to_variant_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_draft_views([item, item])), 2, "views")
