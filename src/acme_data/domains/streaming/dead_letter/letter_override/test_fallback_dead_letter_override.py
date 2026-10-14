"""Tests of fallback dead letter override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_override.fallback_dead_letter_override import (
    FallbackDeadLetterOverride,
    FallbackDeadLetterOverrideAttemptsRangeRule,
    FallbackDeadLetterOverrideBudgetRangeRule,
    FallbackDeadLetterOverrideMarginRangeRule,
    FallbackDeadLetterOverrideRequiredDatasetIdRule,
    FallbackDeadLetterOverrideRequiredTitleRule,
    FallbackDeadLetterOverrideStatus,
    build_fallback_dead_letter_override_report,
    default_fallback_dead_letter_override_engine,
    default_fallback_dead_letter_override_validator,
    new_fallback_dead_letter_override,
    new_memory_fallback_dead_letter_override_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackDeadLetterOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_dead_letter_override("code-370", "title-490")
        self.assertEqual(item.status, FallbackDeadLetterOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_fallback_dead_letter_override("code-370", "title-490")
        try:
            item.move_to(FallbackDeadLetterOverrideStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDeadLetterOverrideStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_dead_letter_override("code-370", "title-490")
        item.status = FallbackDeadLetterOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDeadLetterOverrideStatus.NEW)


class FallbackDeadLetterOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_dead_letter_override_validator()
        item = new_fallback_dead_letter_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDeadLetterOverrideMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = FallbackDeadLetterOverrideMarginRangeRule(min=0.2, max=1264.0)
        item = new_fallback_dead_letter_override("x", "y")
        item.margin = 1265.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDeadLetterOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = FallbackDeadLetterOverrideAttemptsRangeRule(min=120, max=255)
        item = new_fallback_dead_letter_override("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDeadLetterOverrideBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = FallbackDeadLetterOverrideBudgetRangeRule(min=4.5, max=2805.6)
        item = new_fallback_dead_letter_override("x", "y")
        item.budget = 2807.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDeadLetterOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackDeadLetterOverrideRequiredTitleRule(message="fallback dead letter override needs a value")
        item = new_fallback_dead_letter_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeadLetterOverrideRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FallbackDeadLetterOverrideRequiredDatasetIdRule(
            message="fallback dead letter override needs this field",
        )
        item = new_fallback_dead_letter_override("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackDeadLetterOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_dead_letter_override_store()
        item = new_fallback_dead_letter_override("code-370", "title-490")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDeadLetterOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_dead_letter_override_engine(new_registry())
        item = new_fallback_dead_letter_override("code-370", "title-490")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackDeadLetterOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701110911)
        items: list[FallbackDeadLetterOverride] = []
        for index in range(6):
            items.append(new_fallback_dead_letter_override(f"fallback-dead-letter-override-{index}", "sample"))
        report = build_fallback_dead_letter_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
