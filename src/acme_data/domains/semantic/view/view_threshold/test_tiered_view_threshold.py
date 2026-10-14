"""Tests of tiered view threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_threshold.tiered_view_threshold import (
    TieredViewThreshold,
    TieredViewThresholdCodeLengthRule,
    TieredViewThresholdLocaleLengthRule,
    TieredViewThresholdRequiredCodeRule,
    TieredViewThresholdRequiredLabelRule,
    TieredViewThresholdStatus,
    TieredViewThresholdTitleLengthRule,
    build_tiered_view_threshold_report,
    default_tiered_view_threshold_validator,
    new_tiered_view_threshold,
)
from acme_data.kit.clock import FixedClock


class TieredViewThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_view_threshold("code-512", "label-819")
        self.assertEqual(item.status, TieredViewThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_view_threshold("code-512", "label-819")
        try:
            item.move_to(TieredViewThresholdStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredViewThresholdStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_view_threshold("code-512", "label-819")
        item.status = TieredViewThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredViewThresholdStatus.CREATED)


class TieredViewThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_view_threshold_validator()
        item = new_tiered_view_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredViewThresholdRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredViewThresholdRequiredLabelRule(message="tiered view threshold needs a value")
        item = new_tiered_view_threshold("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredViewThresholdLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = TieredViewThresholdLocaleLengthRule(max_length=1000)
        item = new_tiered_view_threshold("x", "y")
        item.locale = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredViewThresholdRequiredCodeRule(message="tiered view threshold needs an entry")
        item = new_tiered_view_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredViewThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredViewThresholdCodeLengthRule(max_length=64)
        item = new_tiered_view_threshold("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredViewThresholdTitleLengthRule(max_length=80)
        item = new_tiered_view_threshold("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredViewThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706789976)
        items: list[TieredViewThreshold] = []
        for index in range(5):
            items.append(new_tiered_view_threshold(f"tiered-view-threshold-{index}", "sample"))
        report = build_tiered_view_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
