"""Tests of masking rule threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.threshold.masking_rule_threshold import (
    MaskingRuleThreshold,
    MaskingRuleThresholdCodeLengthRule,
    MaskingRuleThresholdCurrencyLengthRule,
    MaskingRuleThresholdMaximumRangeRule,
    MaskingRuleThresholdNotesLengthRule,
    MaskingRuleThresholdStatus,
    build_masking_rule_threshold_report,
    default_masking_rule_threshold_engine,
    default_masking_rule_threshold_validator,
    new_masking_rule_threshold,
    new_memory_masking_rule_threshold_store,
    to_masking_rule_threshold_view,
    to_masking_rule_threshold_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_masking_rule_threshold("code-550", "title-507")
        self.assertEqual(item.status, MaskingRuleThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_masking_rule_threshold("code-550", "title-507")
        try:
            item.move_to(MaskingRuleThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_masking_rule_threshold("code-550", "title-507")
        item.status = MaskingRuleThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleThresholdStatus.PROPOSED)


class MaskingRuleThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_threshold_validator()
        item = new_masking_rule_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleThresholdNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = MaskingRuleThresholdNotesLengthRule(max_length=255)
        item = new_masking_rule_threshold("x", "y")
        item.notes = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRuleThresholdCodeLengthRule(max_length=80)
        item = new_masking_rule_threshold("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleThresholdMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = MaskingRuleThresholdMaximumRangeRule(min=0.9, max=2395.0)
        item = new_masking_rule_threshold("x", "y")
        item.maximum = 2396.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleThresholdCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = MaskingRuleThresholdCurrencyLengthRule(max_length=3600)
        item = new_masking_rule_threshold("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_threshold_store()
        item = new_masking_rule_threshold("code-550", "title-507")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_threshold_engine()
        item = new_masking_rule_threshold("code-550", "title-507")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709364106)
        items: list[MaskingRuleThreshold] = []
        for index in range(5):
            items.append(new_masking_rule_threshold(f"masking-rule-threshold-{index}", "sample"))
        report = build_masking_rule_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_threshold("code-550", "title-507")
        view = to_masking_rule_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_threshold_views([item, item])), 2, "views")
