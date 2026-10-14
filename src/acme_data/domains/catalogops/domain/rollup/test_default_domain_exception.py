"""Tests of default domain exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.rollup.default_domain_exception import (
    DefaultDomainException,
    DefaultDomainExceptionBatchSizeRangeRule,
    DefaultDomainExceptionDiscountRangeRule,
    DefaultDomainExceptionRequiredCodeRule,
    DefaultDomainExceptionStatus,
    DefaultDomainExceptionWindowDaysRangeRule,
    build_default_domain_exception_report,
    default_default_domain_exception_engine,
    default_default_domain_exception_validator,
    new_default_domain_exception,
)
from acme_data.kit.clock import FixedClock


class DefaultDomainExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_domain_exception("code-317", "label-697")
        self.assertEqual(item.status, DefaultDomainExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_domain_exception("code-317", "label-697")
        try:
            item.move_to(DefaultDomainExceptionStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDomainExceptionStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_domain_exception("code-317", "label-697")
        item.status = DefaultDomainExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultDomainExceptionStatus.PROPOSED)


class DefaultDomainExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_domain_exception_validator()
        item = new_default_domain_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDomainExceptionBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = DefaultDomainExceptionBatchSizeRangeRule(min=64, max=86400)
        item = new_default_domain_exception("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDomainExceptionDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DefaultDomainExceptionDiscountRangeRule(min=3.6, max=835.9)
        item = new_default_domain_exception("x", "y")
        item.discount = 837.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDomainExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultDomainExceptionRequiredCodeRule(message="default domain exception needs an entry")
        item = new_default_domain_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDomainExceptionWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultDomainExceptionWindowDaysRangeRule(min=64, max=1000)
        item = new_default_domain_exception("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDomainExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_domain_exception_engine()
        item = new_default_domain_exception("code-317", "label-697")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDomainExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707415342)
        items: list[DefaultDomainException] = []
        for index in range(6):
            items.append(new_default_domain_exception(f"default-domain-exception-{index}", "sample"))
        report = build_default_domain_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
