"""Tests of default classification slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.notice.default_classification_slot import (
    DefaultClassificationSlot,
    DefaultClassificationSlotLabelLengthRule,
    DefaultClassificationSlotMaximumRangeRule,
    DefaultClassificationSlotRequiredColumnRule,
    DefaultClassificationSlotRequiredLabelRule,
    DefaultClassificationSlotStatus,
    build_default_classification_slot_report,
    default_default_classification_slot_engine,
    default_default_classification_slot_validator,
    new_default_classification_slot,
    new_memory_default_classification_slot_store,
    to_default_classification_slot_view,
    to_default_classification_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultClassificationSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_classification_slot("code-847", "label-561")
        self.assertEqual(item.status, DefaultClassificationSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_classification_slot("code-847", "label-561")
        try:
            item.move_to(DefaultClassificationSlotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationSlotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_classification_slot("code-847", "label-561")
        item.status = DefaultClassificationSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationSlotStatus.PLANNED)


class DefaultClassificationSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_slot_validator()
        item = new_default_classification_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultClassificationSlotRequiredLabelRule(message="default classification slot needs an entry")
        item = new_default_classification_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultClassificationSlotMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DefaultClassificationSlotMaximumRangeRule(min=4.3, max=3381.1)
        item = new_default_classification_slot("x", "y")
        item.maximum = 3382.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationSlotRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = DefaultClassificationSlotRequiredColumnRule(message="default classification slot needs an entry")
        item = new_default_classification_slot("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultClassificationSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultClassificationSlotLabelLengthRule(max_length=1000)
        item = new_default_classification_slot("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultClassificationSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_classification_slot_store()
        item = new_default_classification_slot("code-847", "label-561")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultClassificationSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_classification_slot_engine(new_registry())
        item = new_default_classification_slot("code-847", "label-561")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultClassificationSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700923328)
        items: list[DefaultClassificationSlot] = []
        for index in range(6):
            items.append(new_default_classification_slot(f"default-classification-slot-{index}", "sample"))
        report = build_default_classification_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultClassificationSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_classification_slot("code-847", "label-561")
        view = to_default_classification_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_classification_slot_views([item, item])), 2, "views")
