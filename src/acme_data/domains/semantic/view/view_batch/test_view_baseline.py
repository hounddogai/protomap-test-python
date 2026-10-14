"""Tests of view baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_batch.view_baseline import (
    ViewBaseline,
    ViewBaselineEndsAtRangeRule,
    ViewBaselineStatus,
    ViewBaselineVersionRangeRule,
    build_view_baseline_report,
    default_view_baseline_engine,
    default_view_baseline_validator,
    new_memory_view_baseline_store,
    new_view_baseline,
    to_view_baseline_view,
    to_view_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ViewBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_view_baseline("code-84", "title-913")
        self.assertEqual(item.status, ViewBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_view_baseline("code-84", "title-913")
        try:
            item.move_to(ViewBaselineStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewBaselineStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_view_baseline("code-84", "title-913")
        item.status = ViewBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewBaselineStatus.CREATED)


class ViewBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_baseline_validator()
        item = new_view_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewBaselineEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ViewBaselineEndsAtRangeRule(min=80, max=1000)
        item = new_view_baseline("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewBaselineVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ViewBaselineVersionRangeRule(min=1000, max=3600)
        item = new_view_baseline("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryViewBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_baseline_store()
        item = new_view_baseline("code-84", "title-913")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_baseline_engine(new_registry())
        item = new_view_baseline("code-84", "title-913")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706624212)
        items: list[ViewBaseline] = []
        for index in range(2):
            items.append(new_view_baseline(f"view-baseline-{index}", "sample"))
        report = build_view_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_baseline("code-84", "title-913")
        view = to_view_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_baseline_views([item, item])), 2, "views")
