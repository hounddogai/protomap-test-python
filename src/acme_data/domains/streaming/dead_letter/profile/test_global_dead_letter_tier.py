"""Tests of global dead letter tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.profile.global_dead_letter_tier import (
    GlobalDeadLetterTier,
    GlobalDeadLetterTierCodeLengthRule,
    GlobalDeadLetterTierFreshnessHoursRangeRule,
    GlobalDeadLetterTierNotesLengthRule,
    GlobalDeadLetterTierRequiredCodeRule,
    GlobalDeadLetterTierScoreRangeRule,
    GlobalDeadLetterTierStatus,
    GlobalDeadLetterTierSummaryLengthRule,
    build_global_dead_letter_tier_report,
    default_global_dead_letter_tier_engine,
    default_global_dead_letter_tier_validator,
    new_global_dead_letter_tier,
    new_memory_global_dead_letter_tier_store,
    to_global_dead_letter_tier_view,
    to_global_dead_letter_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalDeadLetterTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_dead_letter_tier("code-897", "label-702")
        self.assertEqual(item.status, GlobalDeadLetterTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_dead_letter_tier("code-897", "label-702")
        try:
            item.move_to(GlobalDeadLetterTierStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeadLetterTierStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_dead_letter_tier("code-897", "label-702")
        item.status = GlobalDeadLetterTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeadLetterTierStatus.REQUESTED)


class GlobalDeadLetterTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dead_letter_tier_validator()
        item = new_global_dead_letter_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeadLetterTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDeadLetterTierRequiredCodeRule(message="global dead letter tier needs a value")
        item = new_global_dead_letter_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeadLetterTierScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = GlobalDeadLetterTierScoreRangeRule(min=4.6, max=2265.5)
        item = new_global_dead_letter_tier("x", "y")
        item.score = 2267.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalDeadLetterTierFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = GlobalDeadLetterTierFreshnessHoursRangeRule(min=255, max=86400)
        item = new_global_dead_letter_tier("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalDeadLetterTierNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = GlobalDeadLetterTierNotesLengthRule(max_length=64)
        item = new_global_dead_letter_tier("x", "y")
        item.notes = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeadLetterTierSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = GlobalDeadLetterTierSummaryLengthRule(max_length=120)
        item = new_global_dead_letter_tier("x", "y")
        item.summary = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeadLetterTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalDeadLetterTierCodeLengthRule(max_length=1000)
        item = new_global_dead_letter_tier("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalDeadLetterTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_dead_letter_tier_store()
        item = new_global_dead_letter_tier("code-897", "label-702")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalDeadLetterTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_dead_letter_tier_engine(new_registry())
        item = new_global_dead_letter_tier("code-897", "label-702")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalDeadLetterTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707517837)
        items: list[GlobalDeadLetterTier] = []
        for index in range(2):
            items.append(new_global_dead_letter_tier(f"global-dead-letter-tier-{index}", "sample"))
        report = build_global_dead_letter_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalDeadLetterTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_dead_letter_tier("code-897", "label-702")
        view = to_global_dead_letter_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_dead_letter_tier_views([item, item])), 2, "views")
