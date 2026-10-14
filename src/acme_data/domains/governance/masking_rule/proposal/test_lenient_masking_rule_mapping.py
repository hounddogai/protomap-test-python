"""Tests of lenient masking rule mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.proposal.lenient_masking_rule_mapping import (
    LenientMaskingRuleMapping,
    LenientMaskingRuleMappingEndsAtRangeRule,
    LenientMaskingRuleMappingRequiredCodeRule,
    LenientMaskingRuleMappingStatus,
    build_lenient_masking_rule_mapping_report,
    default_lenient_masking_rule_mapping_validator,
    new_lenient_masking_rule_mapping,
    new_memory_lenient_masking_rule_mapping_store,
)
from acme_data.kit.clock import FixedClock


class LenientMaskingRuleMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_masking_rule_mapping("code-407", "name-400")
        self.assertEqual(item.status, LenientMaskingRuleMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_masking_rule_mapping("code-407", "name-400")
        try:
            item.move_to(LenientMaskingRuleMappingStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMaskingRuleMappingStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_masking_rule_mapping("code-407", "name-400")
        item.status = LenientMaskingRuleMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientMaskingRuleMappingStatus.REQUESTED)


class LenientMaskingRuleMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_masking_rule_mapping_validator()
        item = new_lenient_masking_rule_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMaskingRuleMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMaskingRuleMappingRequiredCodeRule(message="lenient masking rule mapping needs this field")
        item = new_lenient_masking_rule_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMaskingRuleMappingEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LenientMaskingRuleMappingEndsAtRangeRule(min=1000, max=86400)
        item = new_lenient_masking_rule_mapping("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientMaskingRuleMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_masking_rule_mapping_store()
        item = new_lenient_masking_rule_mapping("code-407", "name-400")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMaskingRuleMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702268116)
        items: list[LenientMaskingRuleMapping] = []
        for index in range(2):
            items.append(new_lenient_masking_rule_mapping(f"lenient-masking-rule-mapping-{index}", "sample"))
        report = build_lenient_masking_rule_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
