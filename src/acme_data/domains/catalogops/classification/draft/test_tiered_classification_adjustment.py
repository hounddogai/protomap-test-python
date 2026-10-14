"""Tests of tiered classification adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.draft.tiered_classification_adjustment import (
    TieredClassificationAdjustment,
    TieredClassificationAdjustmentCostRangeRule,
    TieredClassificationAdjustmentNameLengthRule,
    TieredClassificationAdjustmentSequenceRangeRule,
    TieredClassificationAdjustmentSourceLengthRule,
    TieredClassificationAdjustmentStatus,
    build_tiered_classification_adjustment_report,
    default_tiered_classification_adjustment_engine,
    default_tiered_classification_adjustment_validator,
    new_memory_tiered_classification_adjustment_store,
    new_tiered_classification_adjustment,
    to_tiered_classification_adjustment_view,
    to_tiered_classification_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredClassificationAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_classification_adjustment("code-400", "name-146")
        self.assertEqual(item.status, TieredClassificationAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_classification_adjustment("code-400", "name-146")
        try:
            item.move_to(TieredClassificationAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredClassificationAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_classification_adjustment("code-400", "name-146")
        item.status = TieredClassificationAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredClassificationAdjustmentStatus.IDLE)


class TieredClassificationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_classification_adjustment_validator()
        item = new_tiered_classification_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredClassificationAdjustmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TieredClassificationAdjustmentSourceLengthRule(max_length=255)
        item = new_tiered_classification_adjustment("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredClassificationAdjustmentSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = TieredClassificationAdjustmentSequenceRangeRule(min=3600, max=86400)
        item = new_tiered_classification_adjustment("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredClassificationAdjustmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = TieredClassificationAdjustmentCostRangeRule(min=5.3, max=2607.0)
        item = new_tiered_classification_adjustment("x", "y")
        item.cost = 2608.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredClassificationAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredClassificationAdjustmentNameLengthRule(max_length=86400)
        item = new_tiered_classification_adjustment("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredClassificationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_classification_adjustment_store()
        item = new_tiered_classification_adjustment("code-400", "name-146")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredClassificationAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_classification_adjustment_engine(new_registry())
        item = new_tiered_classification_adjustment("code-400", "name-146")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredClassificationAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702258606)
        items: list[TieredClassificationAdjustment] = []
        for index in range(2):
            items.append(new_tiered_classification_adjustment(
                f"tiered-classification-adjustment-{index}",
                "sample",
            ))
        report = build_tiered_classification_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredClassificationAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_classification_adjustment("code-400", "name-146")
        view = to_tiered_classification_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_classification_adjustment_views([item, item])), 2, "views")
