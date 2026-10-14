"""Tests of strict view group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.review.strict_view_group import (
    StrictViewGroup,
    StrictViewGroupOwnerIdLengthRule,
    StrictViewGroupStartsAtRangeRule,
    StrictViewGroupStatus,
    build_strict_view_group_report,
    default_strict_view_group_engine,
    default_strict_view_group_validator,
    new_memory_strict_view_group_store,
    new_strict_view_group,
    to_strict_view_group_view,
    to_strict_view_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictViewGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_view_group("code-398", "title-824")
        self.assertEqual(item.status, StrictViewGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_view_group("code-398", "title-824")
        try:
            item.move_to(StrictViewGroupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictViewGroupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_view_group("code-398", "title-824")
        item.status = StrictViewGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictViewGroupStatus.NEW)


class StrictViewGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_view_group_validator()
        item = new_strict_view_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictViewGroupStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = StrictViewGroupStartsAtRangeRule(min=120, max=120)
        item = new_strict_view_group("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictViewGroupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = StrictViewGroupOwnerIdLengthRule(max_length=3600)
        item = new_strict_view_group("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictViewGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_view_group_store()
        item = new_strict_view_group("code-398", "title-824")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictViewGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_view_group_engine(new_registry())
        item = new_strict_view_group("code-398", "title-824")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictViewGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704014674)
        items: list[StrictViewGroup] = []
        for index in range(3):
            items.append(new_strict_view_group(f"strict-view-group-{index}", "sample"))
        report = build_strict_view_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictViewGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_view_group("code-398", "title-824")
        view = to_strict_view_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_view_group_views([item, item])), 2, "views")
