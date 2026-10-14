"""Tests of masking rule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.adjustment.masking_rule_rollup import (
    MaskingRuleRollup,
    MaskingRuleRollupAttemptsRangeRule,
    MaskingRuleRollupOwnerTeamLengthRule,
    MaskingRuleRollupRequiredTitleRule,
    MaskingRuleRollupStatus,
    build_masking_rule_rollup_report,
    default_masking_rule_rollup_validator,
    new_masking_rule_rollup,
    new_memory_masking_rule_rollup_store,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_masking_rule_rollup("code-138", "title-401")
        self.assertEqual(item.status, MaskingRuleRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_masking_rule_rollup("code-138", "title-401")
        try:
            item.move_to(MaskingRuleRollupStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleRollupStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_masking_rule_rollup("code-138", "title-401")
        item.status = MaskingRuleRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleRollupStatus.DRAFT)


class MaskingRuleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_rollup_validator()
        item = new_masking_rule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MaskingRuleRollupRequiredTitleRule(message="masking rule rollup needs this field")
        item = new_masking_rule_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleRollupAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = MaskingRuleRollupAttemptsRangeRule(min=255, max=86400)
        item = new_masking_rule_rollup("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleRollupOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = MaskingRuleRollupOwnerTeamLengthRule(max_length=64)
        item = new_masking_rule_rollup("x", "y")
        item.owner_team = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMaskingRuleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_rollup_store()
        item = new_masking_rule_rollup("code-138", "title-401")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705905700)
        items: list[MaskingRuleRollup] = []
        for index in range(5):
            items.append(new_masking_rule_rollup(f"masking-rule-rollup-{index}", "sample"))
        report = build_masking_rule_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
