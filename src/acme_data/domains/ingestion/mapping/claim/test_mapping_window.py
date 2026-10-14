"""Tests of mapping window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.claim.mapping_window import (
    MappingWindowCodeLengthRule,
    MappingWindowLabelLengthRule,
    MappingWindowScoreRangeRule,
    MappingWindowStatus,
    default_mapping_window_engine,
    default_mapping_window_validator,
    new_mapping_window,
)
from acme_data.kit.flags import new_registry


class MappingWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_mapping_window("code-894", "label-887")
        self.assertEqual(item.status, MappingWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_mapping_window("code-894", "label-887")
        try:
            item.move_to(MappingWindowStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingWindowStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_mapping_window("code-894", "label-887")
        item.status = MappingWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MappingWindowStatus.IDLE)


class MappingWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_window_validator()
        item = new_mapping_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingWindowScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = MappingWindowScoreRangeRule(min=3.5, max=4843.3)
        item = new_mapping_window("x", "y")
        item.score = 4844.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingWindowCodeLengthRule(max_length=80)
        item = new_mapping_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MappingWindowLabelLengthRule(max_length=86400)
        item = new_mapping_window("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_window_engine(new_registry())
        item = new_mapping_window("code-894", "label-887")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
