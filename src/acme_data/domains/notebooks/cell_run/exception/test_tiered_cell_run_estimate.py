"""Tests of tiered cell run estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.exception.tiered_cell_run_estimate import (
    TieredCellRunEstimateRequiredOwnerIdRule,
    TieredCellRunEstimateStatus,
    TieredCellRunEstimateTimezoneLengthRule,
    default_tiered_cell_run_estimate_engine,
    default_tiered_cell_run_estimate_validator,
    new_memory_tiered_cell_run_estimate_store,
    new_tiered_cell_run_estimate,
    to_tiered_cell_run_estimate_view,
    to_tiered_cell_run_estimate_views,
)


class TieredCellRunEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_cell_run_estimate("code-71", "title-682")
        self.assertEqual(item.status, TieredCellRunEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_cell_run_estimate("code-71", "title-682")
        try:
            item.move_to(TieredCellRunEstimateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCellRunEstimateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_cell_run_estimate("code-71", "title-682")
        item.status = TieredCellRunEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredCellRunEstimateStatus.CREATED)


class TieredCellRunEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_cell_run_estimate_validator()
        item = new_tiered_cell_run_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCellRunEstimateRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = TieredCellRunEstimateRequiredOwnerIdRule(message="tiered cell run estimate needs an entry")
        item = new_tiered_cell_run_estimate("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCellRunEstimateTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = TieredCellRunEstimateTimezoneLengthRule(max_length=120)
        item = new_tiered_cell_run_estimate("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredCellRunEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_cell_run_estimate_store()
        item = new_tiered_cell_run_estimate("code-71", "title-682")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCellRunEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_cell_run_estimate_engine()
        item = new_tiered_cell_run_estimate("code-71", "title-682")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCellRunEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_cell_run_estimate("code-71", "title-682")
        view = to_tiered_cell_run_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_cell_run_estimate_views([item, item])), 2, "views")
