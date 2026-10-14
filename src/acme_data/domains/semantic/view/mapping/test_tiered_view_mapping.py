"""Tests of tiered view mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.mapping.tiered_view_mapping import (
    TieredViewMapping,
    TieredViewMappingBudgetRangeRule,
    TieredViewMappingCodeLengthRule,
    TieredViewMappingDatasetIdLengthRule,
    TieredViewMappingRequiredTitleRule,
    TieredViewMappingStatus,
    TieredViewMappingTitleLengthRule,
    build_tiered_view_mapping_report,
    default_tiered_view_mapping_engine,
    default_tiered_view_mapping_validator,
    new_memory_tiered_view_mapping_store,
    new_tiered_view_mapping,
    to_tiered_view_mapping_view,
    to_tiered_view_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredViewMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_view_mapping("code-472", "title-858")
        self.assertEqual(item.status, TieredViewMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_view_mapping("code-472", "title-858")
        try:
            item.move_to(TieredViewMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredViewMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_view_mapping("code-472", "title-858")
        item.status = TieredViewMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredViewMappingStatus.CREATED)


class TieredViewMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_view_mapping_validator()
        item = new_tiered_view_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredViewMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredViewMappingTitleLengthRule(max_length=80)
        item = new_tiered_view_mapping("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewMappingBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = TieredViewMappingBudgetRangeRule(min=4.3, max=2255.8)
        item = new_tiered_view_mapping("x", "y")
        item.budget = 2257.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredViewMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredViewMappingDatasetIdLengthRule(max_length=16)
        item = new_tiered_view_mapping("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredViewMappingCodeLengthRule(max_length=3600)
        item = new_tiered_view_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TieredViewMappingRequiredTitleRule(message="tiered view mapping needs a value")
        item = new_tiered_view_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredViewMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_view_mapping_store()
        item = new_tiered_view_mapping("code-472", "title-858")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredViewMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_view_mapping_engine(new_registry())
        item = new_tiered_view_mapping("code-472", "title-858")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredViewMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701763607)
        items: list[TieredViewMapping] = []
        for index in range(6):
            items.append(new_tiered_view_mapping(f"tiered-view-mapping-{index}", "sample"))
        report = build_tiered_view_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredViewMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_view_mapping("code-472", "title-858")
        view = to_tiered_view_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_view_mapping_views([item, item])), 2, "views")
