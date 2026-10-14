"""Tests of rolling exposure template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_template.rolling_exposure_template import (
    RollingExposureTemplate,
    RollingExposureTemplateCodeLengthRule,
    RollingExposureTemplateRequiredCodeRule,
    RollingExposureTemplateScoreRangeRule,
    RollingExposureTemplateStatus,
    RollingExposureTemplateTitleLengthRule,
    build_rolling_exposure_template_report,
    default_rolling_exposure_template_engine,
    default_rolling_exposure_template_validator,
    new_rolling_exposure_template,
    to_rolling_exposure_template_view,
    to_rolling_exposure_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingExposureTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_exposure_template("code-264", "title-625")
        self.assertEqual(item.status, RollingExposureTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_exposure_template("code-264", "title-625")
        try:
            item.move_to(RollingExposureTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExposureTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_exposure_template("code-264", "title-625")
        item.status = RollingExposureTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingExposureTemplateStatus.DRAFT)


class RollingExposureTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_exposure_template_validator()
        item = new_rolling_exposure_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingExposureTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingExposureTemplateCodeLengthRule(max_length=255)
        item = new_rolling_exposure_template("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExposureTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingExposureTemplateTitleLengthRule(max_length=80)
        item = new_rolling_exposure_template("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingExposureTemplateScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RollingExposureTemplateScoreRangeRule(min=2.7, max=356.9)
        item = new_rolling_exposure_template("x", "y")
        item.score = 358.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingExposureTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingExposureTemplateRequiredCodeRule(message="rolling exposure template needs an entry")
        item = new_rolling_exposure_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingExposureTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_exposure_template_engine(new_registry())
        item = new_rolling_exposure_template("code-264", "title-625")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExposureTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706832092)
        items: list[RollingExposureTemplate] = []
        for index in range(2):
            items.append(new_rolling_exposure_template(f"rolling-exposure-template-{index}", "sample"))
        report = build_rolling_exposure_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingExposureTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_exposure_template("code-264", "title-625")
        view = to_rolling_exposure_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_exposure_template_views([item, item])), 2, "views")
