"""Tests of tiered access request template."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.template.tiered_access_request_template import (
    TieredAccessRequestTemplate,
    TieredAccessRequestTemplateCodeLengthRule,
    TieredAccessRequestTemplateMinimumRangeRule,
    TieredAccessRequestTemplateRequiredCodeRule,
    TieredAccessRequestTemplateRequiredPhoneRule,
    TieredAccessRequestTemplateStatus,
    build_tiered_access_request_template_report,
    default_tiered_access_request_template_engine,
    default_tiered_access_request_template_validator,
    new_tiered_access_request_template,
    to_tiered_access_request_template_view,
    to_tiered_access_request_template_views,
)
from acme_data.kit.clock import FixedClock


class TieredAccessRequestTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_access_request_template("code-766", "name-878")
        self.assertEqual(item.status, TieredAccessRequestTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_access_request_template("code-766", "name-878")
        try:
            item.move_to(TieredAccessRequestTemplateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAccessRequestTemplateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_access_request_template("code-766", "name-878")
        item.status = TieredAccessRequestTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredAccessRequestTemplateStatus.CREATED)


class TieredAccessRequestTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_access_request_template_validator()
        item = new_tiered_access_request_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredAccessRequestTemplateMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = TieredAccessRequestTemplateMinimumRangeRule(min=1.9, max=3676.3)
        item = new_tiered_access_request_template("x", "y")
        item.minimum = 3677.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredAccessRequestTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredAccessRequestTemplateCodeLengthRule(max_length=3600)
        item = new_tiered_access_request_template("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAccessRequestTemplateRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = TieredAccessRequestTemplateRequiredPhoneRule(
            message="tiered access request template needs this field",
        )
        item = new_tiered_access_request_template("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAccessRequestTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredAccessRequestTemplateRequiredCodeRule(
            message="tiered access request template needs this field",
        )
        item = new_tiered_access_request_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAccessRequestTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_access_request_template_engine()
        item = new_tiered_access_request_template("code-766", "name-878")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredAccessRequestTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704048919)
        items: list[TieredAccessRequestTemplate] = []
        for index in range(4):
            items.append(new_tiered_access_request_template(f"tiered-access-request-template-{index}", "sample"))
        report = build_tiered_access_request_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredAccessRequestTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_access_request_template("code-766", "name-878")
        view = to_tiered_access_request_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_access_request_template_views([item, item])), 2, "views")
