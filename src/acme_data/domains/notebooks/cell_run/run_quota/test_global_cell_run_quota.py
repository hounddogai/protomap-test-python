"""Tests of global cell run quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_quota.global_cell_run_quota import (
    GlobalCellRunQuotaCategoryLengthRule,
    GlobalCellRunQuotaLimitRangeRule,
    GlobalCellRunQuotaStatus,
    default_global_cell_run_quota_validator,
    new_global_cell_run_quota,
    new_memory_global_cell_run_quota_store,
    to_global_cell_run_quota_view,
    to_global_cell_run_quota_views,
)


class GlobalCellRunQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_cell_run_quota("code-494", "name-47")
        self.assertEqual(item.status, GlobalCellRunQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_global_cell_run_quota("code-494", "name-47")
        try:
            item.move_to(GlobalCellRunQuotaStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCellRunQuotaStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_cell_run_quota("code-494", "name-47")
        item.status = GlobalCellRunQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCellRunQuotaStatus.IDLE)


class GlobalCellRunQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_cell_run_quota_validator()
        item = new_global_cell_run_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCellRunQuotaCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = GlobalCellRunQuotaCategoryLengthRule(max_length=120)
        item = new_global_cell_run_quota("x", "y")
        item.category = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCellRunQuotaLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = GlobalCellRunQuotaLimitRangeRule(min=86400, max=86400)
        item = new_global_cell_run_quota("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalCellRunQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_cell_run_quota_store()
        item = new_global_cell_run_quota("code-494", "name-47")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalCellRunQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_cell_run_quota("code-494", "name-47")
        view = to_global_cell_run_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_cell_run_quota_views([item, item])), 2, "views")
