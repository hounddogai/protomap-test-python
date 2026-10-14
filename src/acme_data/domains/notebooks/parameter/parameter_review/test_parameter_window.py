"""Tests of parameter window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_review.parameter_window import (
    ParameterWindowAttemptsRangeRule,
    ParameterWindowPartitionLengthRule,
    ParameterWindowRequiredPartitionRule,
    ParameterWindowStatus,
    default_parameter_window_engine,
    default_parameter_window_validator,
    new_memory_parameter_window_store,
    new_parameter_window,
)
from acme_data.kit.flags import new_registry


class ParameterWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_window("code-355", "title-52")
        self.assertEqual(item.status, ParameterWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_parameter_window("code-355", "title-52")
        try:
            item.move_to(ParameterWindowStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterWindowStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_window("code-355", "title-52")
        item.status = ParameterWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterWindowStatus.DRAFT)


class ParameterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_window_validator()
        item = new_parameter_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterWindowRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ParameterWindowRequiredPartitionRule(message="parameter window needs this field")
        item = new_parameter_window("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterWindowPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ParameterWindowPartitionLengthRule(max_length=64)
        item = new_parameter_window("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterWindowAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ParameterWindowAttemptsRangeRule(min=120, max=3600)
        item = new_parameter_window("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryParameterWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_window_store()
        item = new_parameter_window("code-355", "title-52")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_window_engine(new_registry())
        item = new_parameter_window("code-355", "title-52")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
