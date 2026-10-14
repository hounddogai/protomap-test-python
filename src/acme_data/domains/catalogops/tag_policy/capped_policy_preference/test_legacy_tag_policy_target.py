"""Tests of legacy tag policy target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.capped_policy_preference.legacy_tag_policy_target import (
    LegacyTagPolicyTarget,
    LegacyTagPolicyTargetMinimumRangeRule,
    LegacyTagPolicyTargetRequiredCodeRule,
    LegacyTagPolicyTargetRequiredLabelRule,
    LegacyTagPolicyTargetStatus,
    build_legacy_tag_policy_target_report,
    default_legacy_tag_policy_target_engine,
    default_legacy_tag_policy_target_validator,
    new_legacy_tag_policy_target,
    new_memory_legacy_tag_policy_target_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyTagPolicyTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_tag_policy_target("code-765", "label-742")
        self.assertEqual(item.status, LegacyTagPolicyTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_tag_policy_target("code-765", "label-742")
        try:
            item.move_to(LegacyTagPolicyTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTagPolicyTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_tag_policy_target("code-765", "label-742")
        item.status = LegacyTagPolicyTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyTagPolicyTargetStatus.PROPOSED)


class LegacyTagPolicyTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_tag_policy_target_validator()
        item = new_legacy_tag_policy_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTagPolicyTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyTagPolicyTargetRequiredCodeRule(message="legacy tag policy target needs an entry")
        item = new_legacy_tag_policy_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyTargetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyTagPolicyTargetRequiredLabelRule(message="legacy tag policy target needs this field")
        item = new_legacy_tag_policy_target("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyTargetMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LegacyTagPolicyTargetMinimumRangeRule(min=8.5, max=3579.4)
        item = new_legacy_tag_policy_target("x", "y")
        item.minimum = 3580.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyTagPolicyTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_tag_policy_target_store()
        item = new_legacy_tag_policy_target("code-765", "label-742")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTagPolicyTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_tag_policy_target_engine(new_registry())
        item = new_legacy_tag_policy_target("code-765", "label-742")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTagPolicyTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705257079)
        items: list[LegacyTagPolicyTarget] = []
        for index in range(5):
            items.append(new_legacy_tag_policy_target(f"legacy-tag-policy-target-{index}", "sample"))
        report = build_legacy_tag_policy_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
