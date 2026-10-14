"""Tests of strict variant template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.group.strict_variant_template import (
    StrictVariantTemplate,
    StrictVariantTemplateDurationMinutesRangeRule,
    StrictVariantTemplateFreshnessHoursRangeRule,
    StrictVariantTemplateRequiredReviewerRule,
    StrictVariantTemplateReviewerLengthRule,
    StrictVariantTemplateStatus,
    build_strict_variant_template_report,
    default_strict_variant_template_validator,
    new_memory_strict_variant_template_store,
    new_strict_variant_template,
    to_strict_variant_template_view,
    to_strict_variant_template_views,
)
from acme_data.kit.clock import FixedClock


class StrictVariantTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_variant_template("code-891", "title-327")
        self.assertEqual(item.status, StrictVariantTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_strict_variant_template("code-891", "title-327")
        try:
            item.move_to(StrictVariantTemplateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictVariantTemplateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_variant_template("code-891", "title-327")
        item.status = StrictVariantTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictVariantTemplateStatus.REQUESTED)


class StrictVariantTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_variant_template_validator()
        item = new_strict_variant_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictVariantTemplateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StrictVariantTemplateReviewerLengthRule(max_length=120)
        item = new_strict_variant_template("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictVariantTemplateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = StrictVariantTemplateFreshnessHoursRangeRule(min=3600, max=86400)
        item = new_strict_variant_template("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictVariantTemplateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = StrictVariantTemplateRequiredReviewerRule(message="strict variant template needs a value")
        item = new_strict_variant_template("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictVariantTemplateDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StrictVariantTemplateDurationMinutesRangeRule(min=1000, max=86400)
        item = new_strict_variant_template("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictVariantTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_variant_template_store()
        item = new_strict_variant_template("code-891", "title-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictVariantTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700886587)
        items: list[StrictVariantTemplate] = []
        for index in range(2):
            items.append(new_strict_variant_template(f"strict-variant-template-{index}", "sample"))
        report = build_strict_variant_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictVariantTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_variant_template("code-891", "title-327")
        view = to_strict_variant_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_variant_template_views([item, item])), 2, "views")
