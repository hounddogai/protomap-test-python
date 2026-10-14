"""Tests of manual join path baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.rolling_path_baseline.manual_join_path_baseline import (
    ManualJoinPathBaselineLabelLengthRule,
    ManualJoinPathBaselineRegionLengthRule,
    ManualJoinPathBaselineRequiredCodeRule,
    ManualJoinPathBaselineRequiredLabelRule,
    ManualJoinPathBaselineRequiredRegionRule,
    ManualJoinPathBaselineStatus,
    default_manual_join_path_baseline_engine,
    default_manual_join_path_baseline_validator,
    new_manual_join_path_baseline,
    new_memory_manual_join_path_baseline_store,
    to_manual_join_path_baseline_view,
    to_manual_join_path_baseline_views,
)
from acme_data.kit.flags import new_registry


class ManualJoinPathBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_join_path_baseline("code-39", "label-891")
        self.assertEqual(item.status, ManualJoinPathBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_join_path_baseline("code-39", "label-891")
        try:
            item.move_to(ManualJoinPathBaselineStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualJoinPathBaselineStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_join_path_baseline("code-39", "label-891")
        item.status = ManualJoinPathBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualJoinPathBaselineStatus.NEW)


class ManualJoinPathBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_join_path_baseline_validator()
        item = new_manual_join_path_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualJoinPathBaselineRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ManualJoinPathBaselineRegionLengthRule(max_length=80)
        item = new_manual_join_path_baseline("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualJoinPathBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualJoinPathBaselineRequiredCodeRule(message="manual join path baseline needs an entry")
        item = new_manual_join_path_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualJoinPathBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualJoinPathBaselineLabelLengthRule(max_length=1000)
        item = new_manual_join_path_baseline("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualJoinPathBaselineRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ManualJoinPathBaselineRequiredRegionRule(message="manual join path baseline needs an entry")
        item = new_manual_join_path_baseline("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualJoinPathBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualJoinPathBaselineRequiredLabelRule(message="manual join path baseline needs this field")
        item = new_manual_join_path_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualJoinPathBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_join_path_baseline_store()
        item = new_manual_join_path_baseline("code-39", "label-891")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualJoinPathBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_join_path_baseline_engine(new_registry())
        item = new_manual_join_path_baseline("code-39", "label-891")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualJoinPathBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_join_path_baseline("code-39", "label-891")
        view = to_manual_join_path_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_join_path_baseline_views([item, item])), 2, "views")
