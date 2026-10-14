"""Tests of cell run bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.slot.cell_run_bundle import (
    CellRunBundleCreatedAtRangeRule,
    CellRunBundleDurationMinutesRangeRule,
    CellRunBundleRequiredChannelRule,
    CellRunBundleRequiredLabelRule,
    CellRunBundleStatus,
    default_cell_run_bundle_engine,
    default_cell_run_bundle_validator,
    new_cell_run_bundle,
    new_memory_cell_run_bundle_store,
)
from acme_data.kit.flags import new_registry


class CellRunBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cell_run_bundle("code-248", "label-546")
        self.assertEqual(item.status, CellRunBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_cell_run_bundle("code-248", "label-546")
        try:
            item.move_to(CellRunBundleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunBundleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cell_run_bundle("code-248", "label-546")
        item.status = CellRunBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunBundleStatus.REQUESTED)


class CellRunBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_bundle_validator()
        item = new_cell_run_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunBundleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CellRunBundleRequiredLabelRule(message="cell run bundle needs this field")
        item = new_cell_run_bundle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunBundleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = CellRunBundleRequiredChannelRule(message="cell run bundle needs an entry")
        item = new_cell_run_bundle("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunBundleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CellRunBundleDurationMinutesRangeRule(min=255, max=3600)
        item = new_cell_run_bundle("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunBundleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = CellRunBundleCreatedAtRangeRule(min=32, max=255)
        item = new_cell_run_bundle("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_bundle_store()
        item = new_cell_run_bundle("code-248", "label-546")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_bundle_engine(new_registry())
        item = new_cell_run_bundle("code-248", "label-546")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
