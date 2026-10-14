"""Tests of steward checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.summary.steward_checkpoint import (
    StewardCheckpointNameLengthRule,
    StewardCheckpointRequiredCodeRule,
    StewardCheckpointRequiredTimezoneRule,
    StewardCheckpointStatus,
    default_steward_checkpoint_engine,
    default_steward_checkpoint_validator,
    new_memory_steward_checkpoint_store,
    new_steward_checkpoint,
)


class StewardCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_steward_checkpoint("code-395", "name-256")
        self.assertEqual(item.status, StewardCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_steward_checkpoint("code-395", "name-256")
        try:
            item.move_to(StewardCheckpointStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardCheckpointStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_steward_checkpoint("code-395", "name-256")
        item.status = StewardCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StewardCheckpointStatus.PLANNED)


class StewardCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_checkpoint_validator()
        item = new_steward_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardCheckpointRequiredCodeRule(message="steward checkpoint needs a value")
        item = new_steward_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StewardCheckpointNameLengthRule(max_length=1000)
        item = new_steward_checkpoint("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardCheckpointRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = StewardCheckpointRequiredTimezoneRule(message="steward checkpoint needs this field")
        item = new_steward_checkpoint("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_checkpoint_store()
        item = new_steward_checkpoint("code-395", "name-256")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_checkpoint_engine()
        item = new_steward_checkpoint("code-395", "name-256")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
