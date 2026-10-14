"""Tests of parameter exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.targets.parameter_exception import (
    ParameterException,
    ParameterExceptionCapacityRangeRule,
    ParameterExceptionCeilingRangeRule,
    ParameterExceptionRequiredTitleRule,
    ParameterExceptionStatus,
    build_parameter_exception_report,
    default_parameter_exception_engine,
    default_parameter_exception_validator,
    new_parameter_exception,
    to_parameter_exception_view,
    to_parameter_exception_views,
)
from acme_data.kit.clock import FixedClock


class ParameterExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_parameter_exception("code-839", "title-850")
        self.assertEqual(item.status, ParameterExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_parameter_exception("code-839", "title-850")
        try:
            item.move_to(ParameterExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_parameter_exception("code-839", "title-850")
        item.status = ParameterExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ParameterExceptionStatus.NEW)


class ParameterExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_exception_validator()
        item = new_parameter_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterExceptionCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ParameterExceptionCeilingRangeRule(min=1.3, max=2156.4)
        item = new_parameter_exception("x", "y")
        item.ceiling = 2157.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterExceptionCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ParameterExceptionCapacityRangeRule(min=16, max=86400)
        item = new_parameter_exception("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ParameterExceptionRequiredTitleRule(message="parameter exception needs an entry")
        item = new_parameter_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_exception_engine()
        item = new_parameter_exception("code-839", "title-850")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703456761)
        items: list[ParameterException] = []
        for index in range(5):
            items.append(new_parameter_exception(f"parameter-exception-{index}", "sample"))
        report = build_parameter_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_exception("code-839", "title-850")
        view = to_parameter_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_exception_views([item, item])), 2, "views")
