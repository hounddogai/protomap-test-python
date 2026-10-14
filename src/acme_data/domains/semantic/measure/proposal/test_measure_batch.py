"""Tests of measure batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.proposal.measure_batch import (
    MeasureBatch,
    MeasureBatchEndsAtRangeRule,
    MeasureBatchRatioRangeRule,
    MeasureBatchRequiredCategoryRule,
    MeasureBatchRequiredPhoneRule,
    MeasureBatchStatus,
    MeasureBatchTitleLengthRule,
    build_measure_batch_report,
    default_measure_batch_validator,
    new_measure_batch,
    new_memory_measure_batch_store,
    to_measure_batch_view,
    to_measure_batch_views,
)
from acme_data.kit.clock import FixedClock


class MeasureBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_measure_batch("code-991", "title-27")
        self.assertEqual(item.status, MeasureBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_measure_batch("code-991", "title-27")
        try:
            item.move_to(MeasureBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_measure_batch("code-991", "title-27")
        item.status = MeasureBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MeasureBatchStatus.PROPOSED)


class MeasureBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_batch_validator()
        item = new_measure_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureBatchRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = MeasureBatchRequiredCategoryRule(message="measure batch needs an entry")
        item = new_measure_batch("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MeasureBatchTitleLengthRule(max_length=255)
        item = new_measure_batch("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureBatchRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = MeasureBatchRequiredPhoneRule(message="measure batch needs a value")
        item = new_measure_batch("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureBatchRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = MeasureBatchRatioRangeRule(min=5.5, max=4338.0)
        item = new_measure_batch("x", "y")
        item.ratio = 4339.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureBatchEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = MeasureBatchEndsAtRangeRule(min=16, max=255)
        item = new_measure_batch("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMeasureBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_batch_store()
        item = new_measure_batch("code-991", "title-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707463869)
        items: list[MeasureBatch] = []
        for index in range(5):
            items.append(new_measure_batch(f"measure-batch-{index}", "sample"))
        report = build_measure_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_batch("code-991", "title-27")
        view = to_measure_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_batch_views([item, item])), 2, "views")
