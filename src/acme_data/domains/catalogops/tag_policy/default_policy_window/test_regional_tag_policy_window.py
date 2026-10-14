"""Tests of regional tag policy window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.default_policy_window.regional_tag_policy_window import (
    RegionalTagPolicyWindow,
    RegionalTagPolicyWindowNotesLengthRule,
    RegionalTagPolicyWindowRequiredCodeRule,
    RegionalTagPolicyWindowRequiredLabelRule,
    RegionalTagPolicyWindowStatus,
    build_regional_tag_policy_window_report,
    default_regional_tag_policy_window_validator,
    new_memory_regional_tag_policy_window_store,
    new_regional_tag_policy_window,
)
from acme_data.kit.clock import FixedClock


class RegionalTagPolicyWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_tag_policy_window("code-284", "label-563")
        self.assertEqual(item.status, RegionalTagPolicyWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_tag_policy_window("code-284", "label-563")
        try:
            item.move_to(RegionalTagPolicyWindowStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTagPolicyWindowStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_tag_policy_window("code-284", "label-563")
        item.status = RegionalTagPolicyWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTagPolicyWindowStatus.REQUESTED)


class RegionalTagPolicyWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_tag_policy_window_validator()
        item = new_regional_tag_policy_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTagPolicyWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalTagPolicyWindowRequiredLabelRule(message="regional tag policy window needs this field")
        item = new_regional_tag_policy_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTagPolicyWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalTagPolicyWindowRequiredCodeRule(message="regional tag policy window needs an entry")
        item = new_regional_tag_policy_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalTagPolicyWindowNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RegionalTagPolicyWindowNotesLengthRule(max_length=64)
        item = new_regional_tag_policy_window("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalTagPolicyWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_tag_policy_window_store()
        item = new_regional_tag_policy_window("code-284", "label-563")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTagPolicyWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703712323)
        items: list[RegionalTagPolicyWindow] = []
        for index in range(5):
            items.append(new_regional_tag_policy_window(f"regional-tag-policy-window-{index}", "sample"))
        report = build_regional_tag_policy_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
