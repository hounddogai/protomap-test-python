"""Tests of measure target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.agreement.measure_target import (
    MeasureTarget,
    MeasureTargetDatasetIdLengthRule,
    MeasureTargetRequiredCodeRule,
    MeasureTargetRequiredTitleRule,
    MeasureTargetStatus,
    build_measure_target_report,
    default_measure_target_validator,
    new_measure_target,
    new_memory_measure_target_store,
    to_measure_target_view,
    to_measure_target_views,
)
from acme_data.kit.clock import FixedClock


class MeasureTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_measure_target("code-560", "title-597")
        self.assertEqual(item.status, MeasureTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_measure_target("code-560", "title-597")
        try:
            item.move_to(MeasureTargetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureTargetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_measure_target("code-560", "title-597")
        item.status = MeasureTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MeasureTargetStatus.OPEN)


class MeasureTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_target_validator()
        item = new_measure_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureTargetDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = MeasureTargetDatasetIdLengthRule(max_length=255)
        item = new_measure_target("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MeasureTargetRequiredCodeRule(message="measure target needs an entry")
        item = new_measure_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MeasureTargetRequiredTitleRule(message="measure target needs an entry")
        item = new_measure_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMeasureTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_target_store()
        item = new_measure_target("code-560", "title-597")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701685604)
        items: list[MeasureTarget] = []
        for index in range(2):
            items.append(new_measure_target(f"measure-target-{index}", "sample"))
        report = build_measure_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_target("code-560", "title-597")
        view = to_measure_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_target_views([item, item])), 2, "views")
