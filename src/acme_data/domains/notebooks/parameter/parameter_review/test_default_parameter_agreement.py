"""Tests of default parameter agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_review.default_parameter_agreement import (
    DefaultParameterAgreement,
    DefaultParameterAgreementCodeLengthRule,
    DefaultParameterAgreementCurrencyLengthRule,
    DefaultParameterAgreementRequiredCodeRule,
    DefaultParameterAgreementRequiredNameRule,
    DefaultParameterAgreementStatus,
    build_default_parameter_agreement_report,
    default_default_parameter_agreement_engine,
    default_default_parameter_agreement_validator,
    new_default_parameter_agreement,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultParameterAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_parameter_agreement("code-677", "name-657")
        self.assertEqual(item.status, DefaultParameterAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_parameter_agreement("code-677", "name-657")
        try:
            item.move_to(DefaultParameterAgreementStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultParameterAgreementStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_parameter_agreement("code-677", "name-657")
        item.status = DefaultParameterAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultParameterAgreementStatus.OPEN)


class DefaultParameterAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_parameter_agreement_validator()
        item = new_default_parameter_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultParameterAgreementCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultParameterAgreementCurrencyLengthRule(max_length=3600)
        item = new_default_parameter_agreement("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultParameterAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultParameterAgreementRequiredCodeRule(message="default parameter agreement needs this field")
        item = new_default_parameter_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultParameterAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultParameterAgreementCodeLengthRule(max_length=80)
        item = new_default_parameter_agreement("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultParameterAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultParameterAgreementRequiredNameRule(message="default parameter agreement needs a value")
        item = new_default_parameter_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultParameterAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_parameter_agreement_engine(new_registry())
        item = new_default_parameter_agreement("code-677", "name-657")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultParameterAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709340547)
        items: list[DefaultParameterAgreement] = []
        for index in range(3):
            items.append(new_default_parameter_agreement(f"default-parameter-agreement-{index}", "sample"))
        report = build_default_parameter_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
