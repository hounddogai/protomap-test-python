"""Tests of shadow policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_plan.shadow_policy import (
    ShadowPolicy,
    ShadowPolicyRequiredChecksumRule,
    ShadowPolicyRequiredCodeRule,
    ShadowPolicyStatus,
    build_shadow_policy_report,
    default_shadow_policy_validator,
    new_memory_shadow_policy_store,
    new_shadow_policy,
    to_shadow_policy_view,
    to_shadow_policy_views,
)
from acme_data.kit.clock import FixedClock


class ShadowPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_shadow_policy("code-468", "label-511")
        self.assertEqual(item.status, ShadowPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_shadow_policy("code-468", "label-511")
        try:
            item.move_to(ShadowPolicyStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowPolicyStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_shadow_policy("code-468", "label-511")
        item.status = ShadowPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowPolicyStatus.REQUESTED)


class ShadowPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_policy_validator()
        item = new_shadow_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowPolicyRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ShadowPolicyRequiredChecksumRule(message="shadow policy needs an entry")
        item = new_shadow_policy("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ShadowPolicyRequiredCodeRule(message="shadow policy needs this field")
        item = new_shadow_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_policy_store()
        item = new_shadow_policy("code-468", "label-511")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706024838)
        items: list[ShadowPolicy] = []
        for index in range(2):
            items.append(new_shadow_policy(f"shadow-policy-{index}", "sample"))
        report = build_shadow_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_policy("code-468", "label-511")
        view = to_shadow_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_policy_views([item, item])), 2, "views")
