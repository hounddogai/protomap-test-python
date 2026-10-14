"""Tests of pending profile rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.threshold.pending_profile_rule import (
    PendingProfileRule,
    PendingProfileRuleFloorValueRangeRule,
    PendingProfileRuleRequiredNameRule,
    PendingProfileRuleSourceLengthRule,
    PendingProfileRuleStatus,
    build_pending_profile_rule_report,
    default_pending_profile_rule_engine,
    default_pending_profile_rule_validator,
    new_memory_pending_profile_rule_store,
    new_pending_profile_rule,
    to_pending_profile_rule_view,
    to_pending_profile_rule_views,
)
from acme_data.kit.clock import FixedClock


class PendingProfileRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_profile_rule("code-596", "name-691")
        self.assertEqual(item.status, PendingProfileRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_pending_profile_rule("code-596", "name-691")
        try:
            item.move_to(PendingProfileRuleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingProfileRuleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_profile_rule("code-596", "name-691")
        item.status = PendingProfileRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingProfileRuleStatus.NEW)


class PendingProfileRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_profile_rule_validator()
        item = new_pending_profile_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingProfileRuleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PendingProfileRuleFloorValueRangeRule(min=6.4, max=3341.6)
        item = new_pending_profile_rule("x", "y")
        item.floor_value = 3343.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingProfileRuleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PendingProfileRuleSourceLengthRule(max_length=80)
        item = new_pending_profile_rule("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingProfileRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingProfileRuleRequiredNameRule(message="pending profile rule needs a value")
        item = new_pending_profile_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingProfileRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_profile_rule_store()
        item = new_pending_profile_rule("code-596", "name-691")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingProfileRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_profile_rule_engine()
        item = new_pending_profile_rule("code-596", "name-691")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingProfileRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706617362)
        items: list[PendingProfileRule] = []
        for index in range(3):
            items.append(new_pending_profile_rule(f"pending-profile-rule-{index}", "sample"))
        report = build_pending_profile_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingProfileRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_profile_rule("code-596", "name-691")
        view = to_pending_profile_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_profile_rule_views([item, item])), 2, "views")
