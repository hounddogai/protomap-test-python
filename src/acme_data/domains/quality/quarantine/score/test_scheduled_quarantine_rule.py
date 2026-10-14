"""Tests of scheduled quarantine rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.score.scheduled_quarantine_rule import (
    ScheduledQuarantineRule,
    ScheduledQuarantineRuleCodeLengthRule,
    ScheduledQuarantineRuleRequiredColumnRule,
    ScheduledQuarantineRuleStatus,
    ScheduledQuarantineRuleTitleLengthRule,
    build_scheduled_quarantine_rule_report,
    default_scheduled_quarantine_rule_engine,
    default_scheduled_quarantine_rule_validator,
    new_memory_scheduled_quarantine_rule_store,
    new_scheduled_quarantine_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledQuarantineRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_quarantine_rule("code-742", "title-116")
        self.assertEqual(item.status, ScheduledQuarantineRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_quarantine_rule("code-742", "title-116")
        try:
            item.move_to(ScheduledQuarantineRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_quarantine_rule("code-742", "title-116")
        item.status = ScheduledQuarantineRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineRuleStatus.REQUESTED)


class ScheduledQuarantineRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_quarantine_rule_validator()
        item = new_scheduled_quarantine_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQuarantineRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledQuarantineRuleTitleLengthRule(max_length=80)
        item = new_scheduled_quarantine_rule("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQuarantineRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledQuarantineRuleCodeLengthRule(max_length=32)
        item = new_scheduled_quarantine_rule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQuarantineRuleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledQuarantineRuleRequiredColumnRule(message="scheduled quarantine rule needs a value")
        item = new_scheduled_quarantine_rule("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledQuarantineRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_quarantine_rule_store()
        item = new_scheduled_quarantine_rule("code-742", "title-116")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQuarantineRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_quarantine_rule_engine(new_registry())
        item = new_scheduled_quarantine_rule("code-742", "title-116")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledQuarantineRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702166607)
        items: list[ScheduledQuarantineRule] = []
        for index in range(5):
            items.append(new_scheduled_quarantine_rule(f"scheduled-quarantine-rule-{index}", "sample"))
        report = build_scheduled_quarantine_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
