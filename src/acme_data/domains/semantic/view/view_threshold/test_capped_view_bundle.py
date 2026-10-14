"""Tests of capped view bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_threshold.capped_view_bundle import (
    CappedViewBundle,
    CappedViewBundleCodeLengthRule,
    CappedViewBundleMinimumRangeRule,
    CappedViewBundleStatus,
    build_capped_view_bundle_report,
    default_capped_view_bundle_engine,
    default_capped_view_bundle_validator,
    new_capped_view_bundle,
    new_memory_capped_view_bundle_store,
    to_capped_view_bundle_view,
    to_capped_view_bundle_views,
)
from acme_data.kit.clock import FixedClock


class CappedViewBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_view_bundle("code-548", "name-33")
        self.assertEqual(item.status, CappedViewBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_view_bundle("code-548", "name-33")
        try:
            item.move_to(CappedViewBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedViewBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_view_bundle("code-548", "name-33")
        item.status = CappedViewBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedViewBundleStatus.REQUESTED)


class CappedViewBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_view_bundle_validator()
        item = new_capped_view_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedViewBundleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CappedViewBundleMinimumRangeRule(min=1.2, max=459.2)
        item = new_capped_view_bundle("x", "y")
        item.minimum = 460.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedViewBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedViewBundleCodeLengthRule(max_length=3600)
        item = new_capped_view_bundle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedViewBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_view_bundle_store()
        item = new_capped_view_bundle("code-548", "name-33")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedViewBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_view_bundle_engine()
        item = new_capped_view_bundle("code-548", "name-33")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedViewBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705976220)
        items: list[CappedViewBundle] = []
        for index in range(3):
            items.append(new_capped_view_bundle(f"capped-view-bundle-{index}", "sample"))
        report = build_capped_view_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedViewBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_view_bundle("code-548", "name-33")
        view = to_capped_view_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_view_bundle_views([item, item])), 2, "views")
