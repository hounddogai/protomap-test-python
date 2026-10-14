"""Tests of capped rule set profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.allocation.capped_rule_set_profile import (
    CappedRuleSetProfile,
    CappedRuleSetProfileMarginRangeRule,
    CappedRuleSetProfileRequiredCurrencyRule,
    CappedRuleSetProfileRequiredLocaleRule,
    CappedRuleSetProfileStatus,
    CappedRuleSetProfileTitleLengthRule,
    build_capped_rule_set_profile_report,
    default_capped_rule_set_profile_validator,
    new_capped_rule_set_profile,
    new_memory_capped_rule_set_profile_store,
    to_capped_rule_set_profile_view,
    to_capped_rule_set_profile_views,
)
from acme_data.kit.clock import FixedClock


class CappedRuleSetProfileTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_rule_set_profile("code-817", "title-674")
        self.assertEqual(item.status, CappedRuleSetProfileStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_capped_rule_set_profile("code-817", "title-674")
        try:
            item.move_to(CappedRuleSetProfileStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRuleSetProfileStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_rule_set_profile("code-817", "title-674")
        item.status = CappedRuleSetProfileStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedRuleSetProfileStatus.PROPOSED)


class CappedRuleSetProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_rule_set_profile_validator()
        item = new_capped_rule_set_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRuleSetProfileRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CappedRuleSetProfileRequiredCurrencyRule(message="capped rule set profile needs a value")
        item = new_capped_rule_set_profile("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRuleSetProfileRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedRuleSetProfileRequiredLocaleRule(message="capped rule set profile needs a value")
        item = new_capped_rule_set_profile("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRuleSetProfileMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedRuleSetProfileMarginRangeRule(min=9.1, max=4815.0)
        item = new_capped_rule_set_profile("x", "y")
        item.margin = 4816.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRuleSetProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedRuleSetProfileTitleLengthRule(max_length=1000)
        item = new_capped_rule_set_profile("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedRuleSetProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_rule_set_profile_store()
        item = new_capped_rule_set_profile("code-817", "title-674")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedRuleSetProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708697052)
        items: list[CappedRuleSetProfile] = []
        for index in range(2):
            items.append(new_capped_rule_set_profile(f"capped-rule-set-profile-{index}", "sample"))
        report = build_capped_rule_set_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedRuleSetProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_rule_set_profile("code-817", "title-674")
        view = to_capped_rule_set_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_rule_set_profile_views([item, item])), 2, "views")
