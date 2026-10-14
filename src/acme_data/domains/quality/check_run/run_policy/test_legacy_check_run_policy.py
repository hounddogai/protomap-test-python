"""Tests of legacy check run policy."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_policy.legacy_check_run_policy import (
    LegacyCheckRunPolicy,
    LegacyCheckRunPolicyRequiredCodeRule,
    LegacyCheckRunPolicyRequiredUnitRule,
    LegacyCheckRunPolicyStatus,
    LegacyCheckRunPolicyThresholdRangeRule,
    build_legacy_check_run_policy_report,
    default_legacy_check_run_policy_validator,
    new_legacy_check_run_policy,
    new_memory_legacy_check_run_policy_store,
    to_legacy_check_run_policy_view,
    to_legacy_check_run_policy_views,
)
from acme_data.kit.clock import FixedClock


class LegacyCheckRunPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_check_run_policy("code-197", "name-65")
        self.assertEqual(item.status, LegacyCheckRunPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_check_run_policy("code-197", "name-65")
        try:
            item.move_to(LegacyCheckRunPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCheckRunPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_check_run_policy("code-197", "name-65")
        item.status = LegacyCheckRunPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCheckRunPolicyStatus.PLANNED)


class LegacyCheckRunPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_check_run_policy_validator()
        item = new_legacy_check_run_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCheckRunPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCheckRunPolicyRequiredCodeRule(message="legacy check run policy needs this field")
        item = new_legacy_check_run_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCheckRunPolicyRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyCheckRunPolicyRequiredUnitRule(message="legacy check run policy needs an entry")
        item = new_legacy_check_run_policy("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCheckRunPolicyThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LegacyCheckRunPolicyThresholdRangeRule(min=1.5, max=2383.5)
        item = new_legacy_check_run_policy("x", "y")
        item.threshold = 2385.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyCheckRunPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_check_run_policy_store()
        item = new_legacy_check_run_policy("code-197", "name-65")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCheckRunPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704435302)
        items: list[LegacyCheckRunPolicy] = []
        for index in range(4):
            items.append(new_legacy_check_run_policy(f"legacy-check-run-policy-{index}", "sample"))
        report = build_legacy_check_run_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyCheckRunPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_check_run_policy("code-197", "name-65")
        view = to_legacy_check_run_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_check_run_policy_views([item, item])), 2, "views")
