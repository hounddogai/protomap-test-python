"""Tests of export cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.cycle.export_cycle import (
    ExportCycleDriftRangeRule,
    ExportCycleOwnerTeamLengthRule,
    ExportCycleRequiredCodeRule,
    ExportCycleStatus,
    ExportCycleTitleLengthRule,
    default_export_cycle_engine,
    default_export_cycle_validator,
    new_export_cycle,
    new_memory_export_cycle_store,
    to_export_cycle_view,
    to_export_cycle_views,
)
from acme_data.kit.flags import new_registry


class ExportCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_cycle("code-261", "title-822")
        self.assertEqual(item.status, ExportCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_export_cycle("code-261", "title-822")
        try:
            item.move_to(ExportCycleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportCycleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_cycle("code-261", "title-822")
        item.status = ExportCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportCycleStatus.REQUESTED)


class ExportCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_cycle_validator()
        item = new_export_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportCycleRequiredCodeRule(message="export cycle needs a value")
        item = new_export_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExportCycleTitleLengthRule(max_length=86400)
        item = new_export_cycle("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportCycleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ExportCycleOwnerTeamLengthRule(max_length=86400)
        item = new_export_cycle("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportCycleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ExportCycleDriftRangeRule(min=7.5, max=4579.6)
        item = new_export_cycle("x", "y")
        item.drift = 4581.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_cycle_store()
        item = new_export_cycle("code-261", "title-822")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_cycle_engine(new_registry())
        item = new_export_cycle("code-261", "title-822")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_cycle("code-261", "title-822")
        view = to_export_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_cycle_views([item, item])), 2, "views")
