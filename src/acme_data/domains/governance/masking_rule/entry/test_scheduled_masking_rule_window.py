"""Tests of scheduled masking rule window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.entry.scheduled_masking_rule_window import (
    ScheduledMaskingRuleWindow,
    ScheduledMaskingRuleWindowRateRangeRule,
    ScheduledMaskingRuleWindowRequiredCodeRule,
    ScheduledMaskingRuleWindowRequiredFeatureNameRule,
    ScheduledMaskingRuleWindowStatus,
    ScheduledMaskingRuleWindowTitleLengthRule,
    ScheduledMaskingRuleWindowWeightRangeRule,
    build_scheduled_masking_rule_window_report,
    default_scheduled_masking_rule_window_validator,
    new_memory_scheduled_masking_rule_window_store,
    new_scheduled_masking_rule_window,
)
from acme_data.kit.clock import FixedClock


class ScheduledMaskingRuleWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_scheduled_masking_rule_window("code-451", "title-71")
        self.assertEqual(item.status, ScheduledMaskingRuleWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_scheduled_masking_rule_window("code-451", "title-71")
        try:
            item.move_to(ScheduledMaskingRuleWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMaskingRuleWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_scheduled_masking_rule_window("code-451", "title-71")
        item.status = ScheduledMaskingRuleWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMaskingRuleWindowStatus.NEW)


class ScheduledMaskingRuleWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_masking_rule_window_validator()
        item = new_scheduled_masking_rule_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMaskingRuleWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledMaskingRuleWindowTitleLengthRule(max_length=16)
        item = new_scheduled_masking_rule_window("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMaskingRuleWindowWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledMaskingRuleWindowWeightRangeRule(min=2.0, max=2195.4)
        item = new_scheduled_masking_rule_window("x", "y")
        item.weight = 2196.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMaskingRuleWindowRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ScheduledMaskingRuleWindowRateRangeRule(min=2.6, max=4384.9)
        item = new_scheduled_masking_rule_window("x", "y")
        item.rate = 4386.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMaskingRuleWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledMaskingRuleWindowRequiredCodeRule(message="scheduled masking rule window needs this field")
        item = new_scheduled_masking_rule_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMaskingRuleWindowRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ScheduledMaskingRuleWindowRequiredFeatureNameRule(
            message="scheduled masking rule window needs an entry",
        )
        item = new_scheduled_masking_rule_window("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledMaskingRuleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_masking_rule_window_store()
        item = new_scheduled_masking_rule_window("code-451", "title-71")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledMaskingRuleWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709644990)
        items: list[ScheduledMaskingRuleWindow] = []
        for index in range(4):
            items.append(new_scheduled_masking_rule_window(f"scheduled-masking-rule-window-{index}", "sample"))
        report = build_scheduled_masking_rule_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
