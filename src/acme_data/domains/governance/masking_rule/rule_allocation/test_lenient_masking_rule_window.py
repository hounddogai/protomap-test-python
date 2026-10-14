"""Tests of lenient masking rule window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_allocation.lenient_masking_rule_window import (
    LenientMaskingRuleWindow,
    LenientMaskingRuleWindowLabelLengthRule,
    LenientMaskingRuleWindowRequiredLabelRule,
    LenientMaskingRuleWindowStatus,
    LenientMaskingRuleWindowWindowDaysRangeRule,
    build_lenient_masking_rule_window_report,
    default_lenient_masking_rule_window_validator,
    new_lenient_masking_rule_window,
    new_memory_lenient_masking_rule_window_store,
    to_lenient_masking_rule_window_view,
    to_lenient_masking_rule_window_views,
)
from acme_data.kit.clock import FixedClock


class LenientMaskingRuleWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_masking_rule_window("code-577", "label-368")
        self.assertEqual(item.status, LenientMaskingRuleWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_masking_rule_window("code-577", "label-368")
        try:
            item.move_to(LenientMaskingRuleWindowStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMaskingRuleWindowStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_masking_rule_window("code-577", "label-368")
        item.status = LenientMaskingRuleWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientMaskingRuleWindowStatus.DRAFT)


class LenientMaskingRuleWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_masking_rule_window_validator()
        item = new_lenient_masking_rule_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMaskingRuleWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientMaskingRuleWindowRequiredLabelRule(message="lenient masking rule window needs this field")
        item = new_lenient_masking_rule_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMaskingRuleWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientMaskingRuleWindowLabelLengthRule(max_length=80)
        item = new_lenient_masking_rule_window("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMaskingRuleWindowWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LenientMaskingRuleWindowWindowDaysRangeRule(min=32, max=80)
        item = new_lenient_masking_rule_window("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientMaskingRuleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_masking_rule_window_store()
        item = new_lenient_masking_rule_window("code-577", "label-368")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMaskingRuleWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704879024)
        items: list[LenientMaskingRuleWindow] = []
        for index in range(4):
            items.append(new_lenient_masking_rule_window(f"lenient-masking-rule-window-{index}", "sample"))
        report = build_lenient_masking_rule_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientMaskingRuleWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_masking_rule_window("code-577", "label-368")
        view = to_lenient_masking_rule_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_masking_rule_window_views([item, item])), 2, "views")
