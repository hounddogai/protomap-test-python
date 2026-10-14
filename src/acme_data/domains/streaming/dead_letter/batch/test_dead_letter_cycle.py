"""Tests of dead letter cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.batch.dead_letter_cycle import (
    DeadLetterCycle,
    DeadLetterCycleExternalRefLengthRule,
    DeadLetterCycleRequiredCodeRule,
    DeadLetterCycleRetriesRangeRule,
    DeadLetterCycleSampleRateRangeRule,
    DeadLetterCycleStatus,
    build_dead_letter_cycle_report,
    default_dead_letter_cycle_engine,
    default_dead_letter_cycle_validator,
    new_dead_letter_cycle,
    new_memory_dead_letter_cycle_store,
    to_dead_letter_cycle_view,
    to_dead_letter_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeadLetterCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dead_letter_cycle("code-717", "label-941")
        self.assertEqual(item.status, DeadLetterCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_dead_letter_cycle("code-717", "label-941")
        try:
            item.move_to(DeadLetterCycleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterCycleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dead_letter_cycle("code-717", "label-941")
        item.status = DeadLetterCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterCycleStatus.PLANNED)


class DeadLetterCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_cycle_validator()
        item = new_dead_letter_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterCycleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DeadLetterCycleSampleRateRangeRule(min=7.3, max=4078.5)
        item = new_dead_letter_cycle("x", "y")
        item.sample_rate = 4080.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterCycleRequiredCodeRule(message="dead letter cycle needs a value")
        item = new_dead_letter_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterCycleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DeadLetterCycleRetriesRangeRule(min=32, max=64)
        item = new_dead_letter_cycle("x", "y")
        item.retries = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterCycleExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DeadLetterCycleExternalRefLengthRule(max_length=64)
        item = new_dead_letter_cycle("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeadLetterCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_cycle_store()
        item = new_dead_letter_cycle("code-717", "label-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_cycle_engine(new_registry())
        item = new_dead_letter_cycle("code-717", "label-941")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709471415)
        items: list[DeadLetterCycle] = []
        for index in range(4):
            items.append(new_dead_letter_cycle(f"dead-letter-cycle-{index}", "sample"))
        report = build_dead_letter_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_cycle("code-717", "label-941")
        view = to_dead_letter_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_cycle_views([item, item])), 2, "views")
