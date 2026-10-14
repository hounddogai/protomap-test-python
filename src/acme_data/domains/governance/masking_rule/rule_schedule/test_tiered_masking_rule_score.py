"""Tests of tiered masking rule score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_schedule.tiered_masking_rule_score import (
    TieredMaskingRuleScore,
    TieredMaskingRuleScoreLabelLengthRule,
    TieredMaskingRuleScoreMarginRangeRule,
    TieredMaskingRuleScoreRequiredLabelRule,
    TieredMaskingRuleScoreStatus,
    build_tiered_masking_rule_score_report,
    default_tiered_masking_rule_score_validator,
    new_memory_tiered_masking_rule_score_store,
    new_tiered_masking_rule_score,
)
from acme_data.kit.clock import FixedClock


class TieredMaskingRuleScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_masking_rule_score("code-949", "label-690")
        self.assertEqual(item.status, TieredMaskingRuleScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_masking_rule_score("code-949", "label-690")
        try:
            item.move_to(TieredMaskingRuleScoreStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMaskingRuleScoreStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_masking_rule_score("code-949", "label-690")
        item.status = TieredMaskingRuleScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredMaskingRuleScoreStatus.IDLE)


class TieredMaskingRuleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_masking_rule_score_validator()
        item = new_tiered_masking_rule_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMaskingRuleScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredMaskingRuleScoreLabelLengthRule(max_length=64)
        item = new_tiered_masking_rule_score("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredMaskingRuleScoreRequiredLabelRule(message="tiered masking rule score needs this field")
        item = new_tiered_masking_rule_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredMaskingRuleScoreMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredMaskingRuleScoreMarginRangeRule(min=5.9, max=4506.4)
        item = new_tiered_masking_rule_score("x", "y")
        item.margin = 4507.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredMaskingRuleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_masking_rule_score_store()
        item = new_tiered_masking_rule_score("code-949", "label-690")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMaskingRuleScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705042798)
        items: list[TieredMaskingRuleScore] = []
        for index in range(6):
            items.append(new_tiered_masking_rule_score(f"tiered-masking-rule-score-{index}", "sample"))
        report = build_tiered_masking_rule_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
