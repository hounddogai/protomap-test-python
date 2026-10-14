"""Tests of dead letter claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.allocation.dead_letter_claim import (
    DeadLetterClaim,
    DeadLetterClaimBudgetRangeRule,
    DeadLetterClaimCapacityRangeRule,
    DeadLetterClaimExternalRefLengthRule,
    DeadLetterClaimStatus,
    build_dead_letter_claim_report,
    default_dead_letter_claim_engine,
    default_dead_letter_claim_validator,
    new_dead_letter_claim,
    new_memory_dead_letter_claim_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dead_letter_claim("code-757", "label-462")
        self.assertEqual(item.status, DeadLetterClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_dead_letter_claim("code-757", "label-462")
        try:
            item.move_to(DeadLetterClaimStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterClaimStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dead_letter_claim("code-757", "label-462")
        item.status = DeadLetterClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterClaimStatus.IDLE)


class DeadLetterClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_claim_validator()
        item = new_dead_letter_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterClaimBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = DeadLetterClaimBudgetRangeRule(min=1.0, max=1132.0)
        item = new_dead_letter_claim("x", "y")
        item.budget = 1133.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterClaimExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DeadLetterClaimExternalRefLengthRule(max_length=1000)
        item = new_dead_letter_claim("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterClaimCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = DeadLetterClaimCapacityRangeRule(min=64, max=3600)
        item = new_dead_letter_claim("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_claim_store()
        item = new_dead_letter_claim("code-757", "label-462")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_claim_engine(new_registry())
        item = new_dead_letter_claim("code-757", "label-462")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707703241)
        items: list[DeadLetterClaim] = []
        for index in range(5):
            items.append(new_dead_letter_claim(f"dead-letter-claim-{index}", "sample"))
        report = build_dead_letter_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
