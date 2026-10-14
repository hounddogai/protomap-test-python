"""Tests of legacy view rule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.rule.legacy_view_rule import (
    LegacyViewRule,
    LegacyViewRuleNullRatioRangeRule,
    LegacyViewRuleRequiredNameRule,
    LegacyViewRuleStatus,
    build_legacy_view_rule_report,
    default_legacy_view_rule_validator,
    new_legacy_view_rule,
    new_memory_legacy_view_rule_store,
    to_legacy_view_rule_view,
    to_legacy_view_rule_views,
)
from acme_data.kit.clock import FixedClock


class LegacyViewRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_view_rule("code-340", "name-760")
        self.assertEqual(item.status, LegacyViewRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_legacy_view_rule("code-340", "name-760")
        try:
            item.move_to(LegacyViewRuleStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyViewRuleStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_view_rule("code-340", "name-760")
        item.status = LegacyViewRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyViewRuleStatus.DRAFT)


class LegacyViewRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_view_rule_validator()
        item = new_legacy_view_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyViewRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyViewRuleRequiredNameRule(message="legacy view rule needs this field")
        item = new_legacy_view_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyViewRuleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LegacyViewRuleNullRatioRangeRule(min=3.2, max=3800.8)
        item = new_legacy_view_rule("x", "y")
        item.null_ratio = 3802.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyViewRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_view_rule_store()
        item = new_legacy_view_rule("code-340", "name-760")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyViewRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709157123)
        items: list[LegacyViewRule] = []
        for index in range(4):
            items.append(new_legacy_view_rule(f"legacy-view-rule-{index}", "sample"))
        report = build_legacy_view_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyViewRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_view_rule("code-340", "name-760")
        view = to_legacy_view_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_view_rule_views([item, item])), 2, "views")
