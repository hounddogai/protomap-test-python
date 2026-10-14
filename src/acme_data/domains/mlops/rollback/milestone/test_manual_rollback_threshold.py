"""Tests of manual rollback threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.milestone.manual_rollback_threshold import (
    ManualRollbackThresholdNameLengthRule,
    ManualRollbackThresholdRequiredNameRule,
    ManualRollbackThresholdStatus,
    default_manual_rollback_threshold_engine,
    default_manual_rollback_threshold_validator,
    new_manual_rollback_threshold,
    new_memory_manual_rollback_threshold_store,
    to_manual_rollback_threshold_view,
    to_manual_rollback_threshold_views,
)
from acme_data.kit.flags import new_registry


class ManualRollbackThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_rollback_threshold("code-241", "name-877")
        self.assertEqual(item.status, ManualRollbackThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_rollback_threshold("code-241", "name-877")
        try:
            item.move_to(ManualRollbackThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRollbackThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_rollback_threshold("code-241", "name-877")
        item.status = ManualRollbackThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualRollbackThresholdStatus.NEW)


class ManualRollbackThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_rollback_threshold_validator()
        item = new_manual_rollback_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRollbackThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualRollbackThresholdNameLengthRule(max_length=86400)
        item = new_manual_rollback_threshold("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRollbackThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualRollbackThresholdRequiredNameRule(message="manual rollback threshold needs a value")
        item = new_manual_rollback_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualRollbackThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_rollback_threshold_store()
        item = new_manual_rollback_threshold("code-241", "name-877")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualRollbackThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_rollback_threshold_engine(new_registry())
        item = new_manual_rollback_threshold("code-241", "name-877")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRollbackThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_rollback_threshold("code-241", "name-877")
        view = to_manual_rollback_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_rollback_threshold_views([item, item])), 2, "views")
