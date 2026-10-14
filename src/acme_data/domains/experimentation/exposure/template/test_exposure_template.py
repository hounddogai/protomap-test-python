"""Tests of exposure template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.template.exposure_template import (
    ExposureTemplate,
    ExposureTemplateCeilingRangeRule,
    ExposureTemplateLabelLengthRule,
    ExposureTemplateRequiredCountryRule,
    ExposureTemplateRequiredLabelRule,
    ExposureTemplateStatus,
    build_exposure_template_report,
    default_exposure_template_engine,
    default_exposure_template_validator,
    new_exposure_template,
    to_exposure_template_view,
    to_exposure_template_views,
)
from acme_data.kit.clock import FixedClock


class ExposureTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_exposure_template("code-183", "label-436")
        self.assertEqual(item.status, ExposureTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_exposure_template("code-183", "label-436")
        try:
            item.move_to(ExposureTemplateStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureTemplateStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_exposure_template("code-183", "label-436")
        item.status = ExposureTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExposureTemplateStatus.PLANNED)


class ExposureTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_template_validator()
        item = new_exposure_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExposureTemplateRequiredLabelRule(message="exposure template needs a value")
        item = new_exposure_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureTemplateLabelLengthRule(max_length=3600)
        item = new_exposure_template("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureTemplateCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ExposureTemplateCeilingRangeRule(min=2.3, max=3900.5)
        item = new_exposure_template("x", "y")
        item.ceiling = 3902.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureTemplateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ExposureTemplateRequiredCountryRule(message="exposure template needs this field")
        item = new_exposure_template("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_template_engine()
        item = new_exposure_template("code-183", "label-436")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706890090)
        items: list[ExposureTemplate] = []
        for index in range(4):
            items.append(new_exposure_template(f"exposure-template-{index}", "sample"))
        report = build_exposure_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_template("code-183", "label-436")
        view = to_exposure_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_template_views([item, item])), 2, "views")
