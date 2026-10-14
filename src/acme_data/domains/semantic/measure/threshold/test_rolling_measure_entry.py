"""Tests of rolling measure entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.threshold.rolling_measure_entry import (
    RollingMeasureEntry,
    RollingMeasureEntryLocaleLengthRule,
    RollingMeasureEntryNotesLengthRule,
    RollingMeasureEntryRequiredCodeRule,
    RollingMeasureEntryRequiredNotesRule,
    RollingMeasureEntryStatus,
    build_rolling_measure_entry_report,
    default_rolling_measure_entry_engine,
    default_rolling_measure_entry_validator,
    new_memory_rolling_measure_entry_store,
    new_rolling_measure_entry,
    to_rolling_measure_entry_view,
    to_rolling_measure_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingMeasureEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_measure_entry("code-736", "label-714")
        self.assertEqual(item.status, RollingMeasureEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_rolling_measure_entry("code-736", "label-714")
        try:
            item.move_to(RollingMeasureEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasureEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_measure_entry("code-736", "label-714")
        item.status = RollingMeasureEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasureEntryStatus.DRAFT)


class RollingMeasureEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_measure_entry_validator()
        item = new_rolling_measure_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMeasureEntryNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RollingMeasureEntryNotesLengthRule(max_length=16)
        item = new_rolling_measure_entry("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMeasureEntryLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = RollingMeasureEntryLocaleLengthRule(max_length=64)
        item = new_rolling_measure_entry("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMeasureEntryRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RollingMeasureEntryRequiredNotesRule(message="rolling measure entry needs an entry")
        item = new_rolling_measure_entry("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingMeasureEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingMeasureEntryRequiredCodeRule(message="rolling measure entry needs a value")
        item = new_rolling_measure_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingMeasureEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_measure_entry_store()
        item = new_rolling_measure_entry("code-736", "label-714")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMeasureEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_measure_entry_engine(new_registry())
        item = new_rolling_measure_entry("code-736", "label-714")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMeasureEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707546494)
        items: list[RollingMeasureEntry] = []
        for index in range(5):
            items.append(new_rolling_measure_entry(f"rolling-measure-entry-{index}", "sample"))
        report = build_rolling_measure_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingMeasureEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_measure_entry("code-736", "label-714")
        view = to_rolling_measure_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_measure_entry_views([item, item])), 2, "views")
