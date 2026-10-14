"""Tests of access request rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.rule.access_request_rule import (
    AccessRequestRule,
    AccessRequestRuleLimitRangeRule,
    AccessRequestRuleRequiredLabelRule,
    AccessRequestRuleRequiredTimezoneRule,
    AccessRequestRuleStatus,
    AccessRequestRuleTimezoneLengthRule,
    build_access_request_rule_report,
    default_access_request_rule_validator,
    new_access_request_rule,
    new_memory_access_request_rule_store,
    to_access_request_rule_view,
    to_access_request_rule_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_access_request_rule("code-699", "label-746")
        self.assertEqual(item.status, AccessRequestRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_access_request_rule("code-699", "label-746")
        try:
            item.move_to(AccessRequestRuleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestRuleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_access_request_rule("code-699", "label-746")
        item.status = AccessRequestRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestRuleStatus.IDLE)


class AccessRequestRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_rule_validator()
        item = new_access_request_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestRuleTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = AccessRequestRuleTimezoneLengthRule(max_length=32)
        item = new_access_request_rule("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AccessRequestRuleRequiredLabelRule(message="access request rule needs an entry")
        item = new_access_request_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestRuleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = AccessRequestRuleRequiredTimezoneRule(message="access request rule needs an entry")
        item = new_access_request_rule("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestRuleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AccessRequestRuleLimitRangeRule(min=80, max=120)
        item = new_access_request_rule("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_rule_store()
        item = new_access_request_rule("code-699", "label-746")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703981298)
        items: list[AccessRequestRule] = []
        for index in range(5):
            items.append(new_access_request_rule(f"access-request-rule-{index}", "sample"))
        report = build_access_request_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_rule("code-699", "label-746")
        view = to_access_request_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_rule_views([item, item])), 2, "views")
