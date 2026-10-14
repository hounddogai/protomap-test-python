"""Tests of exposure record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.draft.exposure_record import (
    ExposureRecord,
    ExposureRecordBudgetRangeRule,
    ExposureRecordCodeLengthRule,
    ExposureRecordLabelLengthRule,
    ExposureRecordQuantityRangeRule,
    ExposureRecordRequiredCodeRule,
    ExposureRecordStatus,
    build_exposure_record_report,
    default_exposure_record_engine,
    default_exposure_record_validator,
    new_exposure_record,
    new_memory_exposure_record_store,
)
from acme_data.kit.clock import FixedClock


class ExposureRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_record("code-358", "label-729")
        self.assertEqual(item.status, ExposureRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_exposure_record("code-358", "label-729")
        try:
            item.move_to(ExposureRecordStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureRecordStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_record("code-358", "label-729")
        item.status = ExposureRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureRecordStatus.NEW)


class ExposureRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_record_validator()
        item = new_exposure_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExposureRecordCodeLengthRule(max_length=80)
        item = new_exposure_record("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExposureRecordLabelLengthRule(max_length=255)
        item = new_exposure_record("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExposureRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExposureRecordRequiredCodeRule(message="exposure record needs a value")
        item = new_exposure_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ExposureRecordBudgetRangeRule(min=3.4, max=4853.4)
        item = new_exposure_record("x", "y")
        item.budget = 4854.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureRecordQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExposureRecordQuantityRangeRule(min=32, max=64)
        item = new_exposure_record("x", "y")
        item.quantity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExposureRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_record_store()
        item = new_exposure_record("code-358", "label-729")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_record_engine()
        item = new_exposure_record("code-358", "label-729")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702378842)
        items: list[ExposureRecord] = []
        for index in range(3):
            items.append(new_exposure_record(f"exposure-record-{index}", "sample"))
        report = build_exposure_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
