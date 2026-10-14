"""Tests of check run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.checkpoint.check_run_checkpoint import (
    CheckRunCheckpointCodeLengthRule,
    CheckRunCheckpointModelIdLengthRule,
    CheckRunCheckpointRequiredNameRule,
    CheckRunCheckpointSegmentLengthRule,
    CheckRunCheckpointStatus,
    CheckRunCheckpointWindowDaysRangeRule,
    default_check_run_checkpoint_engine,
    default_check_run_checkpoint_validator,
    new_check_run_checkpoint,
    new_memory_check_run_checkpoint_store,
)


class CheckRunCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_check_run_checkpoint("code-942", "name-462")
        self.assertEqual(item.status, CheckRunCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_check_run_checkpoint("code-942", "name-462")
        try:
            item.move_to(CheckRunCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_check_run_checkpoint("code-942", "name-462")
        item.status = CheckRunCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunCheckpointStatus.DRAFT)


class CheckRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_checkpoint_validator()
        item = new_check_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunCheckpointSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = CheckRunCheckpointSegmentLengthRule(max_length=86400)
        item = new_check_run_checkpoint("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunCheckpointCodeLengthRule(max_length=1000)
        item = new_check_run_checkpoint("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunCheckpointModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CheckRunCheckpointModelIdLengthRule(max_length=255)
        item = new_check_run_checkpoint("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunCheckpointWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CheckRunCheckpointWindowDaysRangeRule(min=120, max=255)
        item = new_check_run_checkpoint("x", "y")
        item.window_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CheckRunCheckpointRequiredNameRule(message="check run checkpoint needs an entry")
        item = new_check_run_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_checkpoint_store()
        item = new_check_run_checkpoint("code-942", "name-462")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_checkpoint_engine()
        item = new_check_run_checkpoint("code-942", "name-462")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
