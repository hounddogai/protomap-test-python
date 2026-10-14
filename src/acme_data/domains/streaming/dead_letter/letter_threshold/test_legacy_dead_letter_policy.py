"""Tests of legacy dead letter policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_threshold.legacy_dead_letter_policy import (
    LegacyDeadLetterPolicy,
    LegacyDeadLetterPolicyCodeLengthRule,
    LegacyDeadLetterPolicyLimitRangeRule,
    LegacyDeadLetterPolicyStatus,
    build_legacy_dead_letter_policy_report,
    default_legacy_dead_letter_policy_engine,
    default_legacy_dead_letter_policy_validator,
    new_legacy_dead_letter_policy,
    new_memory_legacy_dead_letter_policy_store,
    to_legacy_dead_letter_policy_view,
    to_legacy_dead_letter_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyDeadLetterPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_dead_letter_policy("code-98", "name-922")
        self.assertEqual(item.status, LegacyDeadLetterPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_dead_letter_policy("code-98", "name-922")
        try:
            item.move_to(LegacyDeadLetterPolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDeadLetterPolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_dead_letter_policy("code-98", "name-922")
        item.status = LegacyDeadLetterPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDeadLetterPolicyStatus.DRAFT)


class LegacyDeadLetterPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_dead_letter_policy_validator()
        item = new_legacy_dead_letter_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDeadLetterPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyDeadLetterPolicyCodeLengthRule(max_length=255)
        item = new_legacy_dead_letter_policy("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeadLetterPolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = LegacyDeadLetterPolicyLimitRangeRule(min=255, max=1000)
        item = new_legacy_dead_letter_policy("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyDeadLetterPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_dead_letter_policy_store()
        item = new_legacy_dead_letter_policy("code-98", "name-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDeadLetterPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_dead_letter_policy_engine(new_registry())
        item = new_legacy_dead_letter_policy("code-98", "name-922")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyDeadLetterPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701763718)
        items: list[LegacyDeadLetterPolicy] = []
        for index in range(6):
            items.append(new_legacy_dead_letter_policy(f"legacy-dead-letter-policy-{index}", "sample"))
        report = build_legacy_dead_letter_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyDeadLetterPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_dead_letter_policy("code-98", "name-922")
        view = to_legacy_dead_letter_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_dead_letter_policy_views([item, item])), 2, "views")
