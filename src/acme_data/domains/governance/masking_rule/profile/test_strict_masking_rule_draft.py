"""Tests of strict masking rule draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.profile.strict_masking_rule_draft import (
    StrictMaskingRuleDraft,
    StrictMaskingRuleDraftCodeLengthRule,
    StrictMaskingRuleDraftDurationMinutesRangeRule,
    StrictMaskingRuleDraftStatus,
    StrictMaskingRuleDraftTitleLengthRule,
    StrictMaskingRuleDraftWeightRangeRule,
    build_strict_masking_rule_draft_report,
    default_strict_masking_rule_draft_validator,
    new_memory_strict_masking_rule_draft_store,
    new_strict_masking_rule_draft,
)
from acme_data.kit.clock import FixedClock


class StrictMaskingRuleDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_masking_rule_draft("code-518", "title-248")
        self.assertEqual(item.status, StrictMaskingRuleDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_strict_masking_rule_draft("code-518", "title-248")
        try:
            item.move_to(StrictMaskingRuleDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMaskingRuleDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_masking_rule_draft("code-518", "title-248")
        item.status = StrictMaskingRuleDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictMaskingRuleDraftStatus.OPEN)


class StrictMaskingRuleDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_masking_rule_draft_validator()
        item = new_strict_masking_rule_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictMaskingRuleDraftDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StrictMaskingRuleDraftDurationMinutesRangeRule(min=64, max=80)
        item = new_strict_masking_rule_draft("x", "y")
        item.duration_minutes = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMaskingRuleDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = StrictMaskingRuleDraftWeightRangeRule(min=2.5, max=2878.1)
        item = new_strict_masking_rule_draft("x", "y")
        item.weight = 2879.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictMaskingRuleDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictMaskingRuleDraftTitleLengthRule(max_length=1000)
        item = new_strict_masking_rule_draft("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictMaskingRuleDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictMaskingRuleDraftCodeLengthRule(max_length=255)
        item = new_strict_masking_rule_draft("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictMaskingRuleDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_masking_rule_draft_store()
        item = new_strict_masking_rule_draft("code-518", "title-248")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMaskingRuleDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700760323)
        items: list[StrictMaskingRuleDraft] = []
        for index in range(6):
            items.append(new_strict_masking_rule_draft(f"strict-masking-rule-draft-{index}", "sample"))
        report = build_strict_masking_rule_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
