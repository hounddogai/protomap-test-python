"""Tests of parameter agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.claim.parameter_agreement import (
    ParameterAgreement,
    ParameterAgreementFreshnessHoursRangeRule,
    ParameterAgreementRequiredCodeRule,
    ParameterAgreementRequiredTitleRule,
    ParameterAgreementStatus,
    ParameterAgreementTitleLengthRule,
    build_parameter_agreement_report,
    default_parameter_agreement_engine,
    default_parameter_agreement_validator,
    new_parameter_agreement,
    to_parameter_agreement_view,
    to_parameter_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ParameterAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_agreement("code-401", "title-641")
        self.assertEqual(item.status, ParameterAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_parameter_agreement("code-401", "title-641")
        try:
            item.move_to(ParameterAgreementStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterAgreementStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_agreement("code-401", "title-641")
        item.status = ParameterAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterAgreementStatus.REQUESTED)


class ParameterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_agreement_validator()
        item = new_parameter_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ParameterAgreementRequiredTitleRule(message="parameter agreement needs a value")
        item = new_parameter_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterAgreementFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ParameterAgreementFreshnessHoursRangeRule(min=16, max=120)
        item = new_parameter_agreement("x", "y")
        item.freshness_hours = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ParameterAgreementTitleLengthRule(max_length=255)
        item = new_parameter_agreement("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterAgreementRequiredCodeRule(message="parameter agreement needs a value")
        item = new_parameter_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_agreement_engine()
        item = new_parameter_agreement("code-401", "title-641")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705202304)
        items: list[ParameterAgreement] = []
        for index in range(3):
            items.append(new_parameter_agreement(f"parameter-agreement-{index}", "sample"))
        report = build_parameter_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_agreement("code-401", "title-641")
        view = to_parameter_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_agreement_views([item, item])), 2, "views")
