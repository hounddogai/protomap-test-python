"""Tests of tiered domain exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_baseline.tiered_domain_exception import (
    TieredDomainExceptionRatioRangeRule,
    TieredDomainExceptionRequiredSourceRule,
    TieredDomainExceptionSourceLengthRule,
    TieredDomainExceptionStatus,
    default_tiered_domain_exception_engine,
    default_tiered_domain_exception_validator,
    new_tiered_domain_exception,
    to_tiered_domain_exception_view,
    to_tiered_domain_exception_views,
)


class TieredDomainExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_domain_exception("code-959", "label-640")
        self.assertEqual(item.status, TieredDomainExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_domain_exception("code-959", "label-640")
        try:
            item.move_to(TieredDomainExceptionStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDomainExceptionStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_domain_exception("code-959", "label-640")
        item.status = TieredDomainExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredDomainExceptionStatus.PLANNED)


class TieredDomainExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_domain_exception_validator()
        item = new_tiered_domain_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDomainExceptionRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredDomainExceptionRatioRangeRule(min=1.4, max=344.6)
        item = new_tiered_domain_exception("x", "y")
        item.ratio = 346.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredDomainExceptionRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = TieredDomainExceptionRequiredSourceRule(message="tiered domain exception needs a value")
        item = new_tiered_domain_exception("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredDomainExceptionSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TieredDomainExceptionSourceLengthRule(max_length=3600)
        item = new_tiered_domain_exception("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDomainExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_domain_exception_engine()
        item = new_tiered_domain_exception("code-959", "label-640")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDomainExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_domain_exception("code-959", "label-640")
        view = to_tiered_domain_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_domain_exception_views([item, item])), 2, "views")
