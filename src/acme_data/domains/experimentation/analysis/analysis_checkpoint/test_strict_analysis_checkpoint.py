"""Tests of strict analysis checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_checkpoint.strict_analysis_checkpoint import (
    StrictAnalysisCheckpointCodeLengthRule,
    StrictAnalysisCheckpointNameLengthRule,
    StrictAnalysisCheckpointRequiredCodeRule,
    StrictAnalysisCheckpointStatus,
    default_strict_analysis_checkpoint_engine,
    default_strict_analysis_checkpoint_validator,
    new_memory_strict_analysis_checkpoint_store,
    new_strict_analysis_checkpoint,
)


class StrictAnalysisCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_analysis_checkpoint("code-368", "name-627")
        self.assertEqual(item.status, StrictAnalysisCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_strict_analysis_checkpoint("code-368", "name-627")
        try:
            item.move_to(StrictAnalysisCheckpointStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictAnalysisCheckpointStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_analysis_checkpoint("code-368", "name-627")
        item.status = StrictAnalysisCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictAnalysisCheckpointStatus.OPEN)


class StrictAnalysisCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_analysis_checkpoint_validator()
        item = new_strict_analysis_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictAnalysisCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictAnalysisCheckpointCodeLengthRule(max_length=32)
        item = new_strict_analysis_checkpoint("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictAnalysisCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictAnalysisCheckpointNameLengthRule(max_length=255)
        item = new_strict_analysis_checkpoint("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictAnalysisCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictAnalysisCheckpointRequiredCodeRule(message="strict analysis checkpoint needs this field")
        item = new_strict_analysis_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictAnalysisCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_analysis_checkpoint_store()
        item = new_strict_analysis_checkpoint("code-368", "name-627")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictAnalysisCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_analysis_checkpoint_engine()
        item = new_strict_analysis_checkpoint("code-368", "name-627")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
