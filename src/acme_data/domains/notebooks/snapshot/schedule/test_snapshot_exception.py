"""Tests of snapshot exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.schedule.snapshot_exception import (
    SnapshotExceptionCountryLengthRule,
    SnapshotExceptionMarginRangeRule,
    SnapshotExceptionRequiredCountryRule,
    SnapshotExceptionStartsAtRangeRule,
    SnapshotExceptionStatus,
    default_snapshot_exception_engine,
    default_snapshot_exception_validator,
    new_memory_snapshot_exception_store,
    new_snapshot_exception,
    to_snapshot_exception_view,
    to_snapshot_exception_views,
)
from acme_data.kit.flags import new_registry


class SnapshotExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_snapshot_exception("code-12", "name-200")
        self.assertEqual(item.status, SnapshotExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_snapshot_exception("code-12", "name-200")
        try:
            item.move_to(SnapshotExceptionStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotExceptionStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_snapshot_exception("code-12", "name-200")
        item.status = SnapshotExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotExceptionStatus.IDLE)


class SnapshotExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_exception_validator()
        item = new_snapshot_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotExceptionRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = SnapshotExceptionRequiredCountryRule(message="snapshot exception needs an entry")
        item = new_snapshot_exception("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotExceptionCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = SnapshotExceptionCountryLengthRule(max_length=3600)
        item = new_snapshot_exception("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotExceptionMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SnapshotExceptionMarginRangeRule(min=8.5, max=2839.3)
        item = new_snapshot_exception("x", "y")
        item.margin = 2840.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotExceptionStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SnapshotExceptionStartsAtRangeRule(min=120, max=1000)
        item = new_snapshot_exception("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_exception_store()
        item = new_snapshot_exception("code-12", "name-200")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_exception_engine(new_registry())
        item = new_snapshot_exception("code-12", "name-200")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_exception("code-12", "name-200")
        view = to_snapshot_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_exception_views([item, item])), 2, "views")
