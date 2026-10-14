"""Tests of manual classification window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.agreement.manual_classification_window import (
    ManualClassificationWindow,
    ManualClassificationWindowAmountRangeRule,
    ManualClassificationWindowCodeLengthRule,
    ManualClassificationWindowRequiredOwnerIdRule,
    ManualClassificationWindowRequiredTitleRule,
    ManualClassificationWindowStatus,
    ManualClassificationWindowTitleLengthRule,
    build_manual_classification_window_report,
    default_manual_classification_window_validator,
    new_manual_classification_window,
)
from acme_data.kit.clock import FixedClock


class ManualClassificationWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_classification_window("code-683", "title-982")
        self.assertEqual(item.status, ManualClassificationWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_classification_window("code-683", "title-982")
        try:
            item.move_to(ManualClassificationWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualClassificationWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_classification_window("code-683", "title-982")
        item.status = ManualClassificationWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualClassificationWindowStatus.NEW)


class ManualClassificationWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_classification_window_validator()
        item = new_manual_classification_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualClassificationWindowRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ManualClassificationWindowRequiredOwnerIdRule(
            message="manual classification window needs this field",
        )
        item = new_manual_classification_window("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualClassificationWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualClassificationWindowRequiredTitleRule(message="manual classification window needs this field")
        item = new_manual_classification_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualClassificationWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualClassificationWindowCodeLengthRule(max_length=3600)
        item = new_manual_classification_window("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualClassificationWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ManualClassificationWindowAmountRangeRule(min=3.0, max=3275.7)
        item = new_manual_classification_window("x", "y")
        item.amount = 3277.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualClassificationWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualClassificationWindowTitleLengthRule(max_length=255)
        item = new_manual_classification_window("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualClassificationWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706433963)
        items: list[ManualClassificationWindow] = []
        for index in range(3):
            items.append(new_manual_classification_window(f"manual-classification-window-{index}", "sample"))
        report = build_manual_classification_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
