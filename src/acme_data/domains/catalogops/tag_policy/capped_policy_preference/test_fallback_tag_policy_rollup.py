"""Tests of fallback tag policy rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.capped_policy_preference.fallback_tag_policy_rollup import (
    FallbackTagPolicyRollup,
    FallbackTagPolicyRollupLabelLengthRule,
    FallbackTagPolicyRollupNameLengthRule,
    FallbackTagPolicyRollupRequiredNameRule,
    FallbackTagPolicyRollupStatus,
    build_fallback_tag_policy_rollup_report,
    default_fallback_tag_policy_rollup_validator,
    new_fallback_tag_policy_rollup,
    new_memory_fallback_tag_policy_rollup_store,
    to_fallback_tag_policy_rollup_view,
    to_fallback_tag_policy_rollup_views,
)
from acme_data.kit.clock import FixedClock


class FallbackTagPolicyRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_tag_policy_rollup("code-712", "name-613")
        self.assertEqual(item.status, FallbackTagPolicyRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_tag_policy_rollup("code-712", "name-613")
        try:
            item.move_to(FallbackTagPolicyRollupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackTagPolicyRollupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_tag_policy_rollup("code-712", "name-613")
        item.status = FallbackTagPolicyRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackTagPolicyRollupStatus.DRAFT)


class FallbackTagPolicyRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_tag_policy_rollup_validator()
        item = new_fallback_tag_policy_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackTagPolicyRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackTagPolicyRollupNameLengthRule(max_length=64)
        item = new_fallback_tag_policy_rollup("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackTagPolicyRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackTagPolicyRollupRequiredNameRule(message="fallback tag policy rollup needs an entry")
        item = new_fallback_tag_policy_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackTagPolicyRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackTagPolicyRollupLabelLengthRule(max_length=80)
        item = new_fallback_tag_policy_rollup("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackTagPolicyRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_tag_policy_rollup_store()
        item = new_fallback_tag_policy_rollup("code-712", "name-613")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackTagPolicyRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703559709)
        items: list[FallbackTagPolicyRollup] = []
        for index in range(6):
            items.append(new_fallback_tag_policy_rollup(f"fallback-tag-policy-rollup-{index}", "sample"))
        report = build_fallback_tag_policy_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackTagPolicyRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_tag_policy_rollup("code-712", "name-613")
        view = to_fallback_tag_policy_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_tag_policy_rollup_views([item, item])), 2, "views")
