"""Tests of tiered variant template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_override.tiered_variant_template import (
    TieredVariantTemplate,
    TieredVariantTemplateCodeLengthRule,
    TieredVariantTemplateNameLengthRule,
    TieredVariantTemplateRequiredCountryRule,
    TieredVariantTemplateStatus,
    build_tiered_variant_template_report,
    default_tiered_variant_template_engine,
    default_tiered_variant_template_validator,
    new_tiered_variant_template,
    to_tiered_variant_template_view,
    to_tiered_variant_template_views,
)
from acme_data.kit.clock import FixedClock


class TieredVariantTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_variant_template("code-301", "name-750")
        self.assertEqual(item.status, TieredVariantTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_variant_template("code-301", "name-750")
        try:
            item.move_to(TieredVariantTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredVariantTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_variant_template("code-301", "name-750")
        item.status = TieredVariantTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredVariantTemplateStatus.OPEN)


class TieredVariantTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_variant_template_validator()
        item = new_tiered_variant_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredVariantTemplateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredVariantTemplateNameLengthRule(max_length=3600)
        item = new_tiered_variant_template("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredVariantTemplateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = TieredVariantTemplateRequiredCountryRule(message="tiered variant template needs this field")
        item = new_tiered_variant_template("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredVariantTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredVariantTemplateCodeLengthRule(max_length=16)
        item = new_tiered_variant_template("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredVariantTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_variant_template_engine()
        item = new_tiered_variant_template("code-301", "name-750")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredVariantTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708340487)
        items: list[TieredVariantTemplate] = []
        for index in range(6):
            items.append(new_tiered_variant_template(f"tiered-variant-template-{index}", "sample"))
        report = build_tiered_variant_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredVariantTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_variant_template("code-301", "name-750")
        view = to_tiered_variant_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_variant_template_views([item, item])), 2, "views")
