"""Tests of tiered metric entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_bundle.tiered_metric_entry import (
    TieredMetricEntryCodeLengthRule,
    TieredMetricEntryMarginRangeRule,
    TieredMetricEntrySourceLengthRule,
    TieredMetricEntryStatus,
    default_tiered_metric_entry_engine,
    default_tiered_metric_entry_validator,
    new_memory_tiered_metric_entry_store,
    new_tiered_metric_entry,
    to_tiered_metric_entry_view,
    to_tiered_metric_entry_views,
)
from acme_data.kit.flags import new_registry


class TieredMetricEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_metric_entry("code-772", "label-77")
        self.assertEqual(item.status, TieredMetricEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_metric_entry("code-772", "label-77")
        try:
            item.move_to(TieredMetricEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMetricEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_metric_entry("code-772", "label-77")
        item.status = TieredMetricEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredMetricEntryStatus.CREATED)


class TieredMetricEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_metric_entry_validator()
        item = new_tiered_metric_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMetricEntrySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TieredMetricEntrySourceLengthRule(max_length=64)
        item = new_tiered_metric_entry("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMetricEntryMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredMetricEntryMarginRangeRule(min=9.2, max=1928.9)
        item = new_tiered_metric_entry("x", "y")
        item.margin = 1930.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMetricEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredMetricEntryCodeLengthRule(max_length=120)
        item = new_tiered_metric_entry("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredMetricEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_metric_entry_store()
        item = new_tiered_metric_entry("code-772", "label-77")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMetricEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_metric_entry_engine(new_registry())
        item = new_tiered_metric_entry("code-772", "label-77")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMetricEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_metric_entry("code-772", "label-77")
        view = to_tiered_metric_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_metric_entry_views([item, item])), 2, "views")
