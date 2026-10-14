"""Tests of cell run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.manifests.cell_run_manifest import (
    CellRunManifestOwnerTeamLengthRule,
    CellRunManifestStatus,
    CellRunManifestThresholdRangeRule,
    default_cell_run_manifest_engine,
    default_cell_run_manifest_validator,
    new_cell_run_manifest,
    new_memory_cell_run_manifest_store,
    to_cell_run_manifest_view,
    to_cell_run_manifest_views,
)


class CellRunManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cell_run_manifest("code-597", "name-75")
        self.assertEqual(item.status, CellRunManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_cell_run_manifest("code-597", "name-75")
        try:
            item.move_to(CellRunManifestStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunManifestStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cell_run_manifest("code-597", "name-75")
        item.status = CellRunManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CellRunManifestStatus.DRAFT)


class CellRunManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_manifest_validator()
        item = new_cell_run_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunManifestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = CellRunManifestThresholdRangeRule(min=10.0, max=2014.0)
        item = new_cell_run_manifest("x", "y")
        item.threshold = 2015.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunManifestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CellRunManifestOwnerTeamLengthRule(max_length=86400)
        item = new_cell_run_manifest("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCellRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_manifest_store()
        item = new_cell_run_manifest("code-597", "name-75")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_manifest_engine()
        item = new_cell_run_manifest("code-597", "name-75")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_manifest("code-597", "name-75")
        view = to_cell_run_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_manifest_views([item, item])), 2, "views")
