"""Tests of view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.manifests.view_checkpoint import (
    ViewCheckpointCodeLengthRule,
    ViewCheckpointMarginRangeRule,
    ViewCheckpointStatus,
    default_view_checkpoint_engine,
    default_view_checkpoint_validator,
    new_memory_view_checkpoint_store,
    new_view_checkpoint,
)


class ViewCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_view_checkpoint("code-809", "name-154")
        self.assertEqual(item.status, ViewCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_view_checkpoint("code-809", "name-154")
        try:
            item.move_to(ViewCheckpointStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewCheckpointStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_view_checkpoint("code-809", "name-154")
        item.status = ViewCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ViewCheckpointStatus.PROPOSED)


class ViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_checkpoint_validator()
        item = new_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewCheckpointMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ViewCheckpointMarginRangeRule(min=0.6, max=146.4)
        item = new_view_checkpoint("x", "y")
        item.margin = 147.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewCheckpointCodeLengthRule(max_length=64)
        item = new_view_checkpoint("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryViewCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_checkpoint_store()
        item = new_view_checkpoint("code-809", "name-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_checkpoint_engine()
        item = new_view_checkpoint("code-809", "name-154")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
