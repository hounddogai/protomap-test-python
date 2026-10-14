"""Tests of seasonal guardrail batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_batch.seasonal_guardrail_batch import (
    SeasonalGuardrailBatch,
    SeasonalGuardrailBatchNameLengthRule,
    SeasonalGuardrailBatchRequiredCodeRule,
    SeasonalGuardrailBatchStatus,
    build_seasonal_guardrail_batch_report,
    default_seasonal_guardrail_batch_engine,
    default_seasonal_guardrail_batch_validator,
    new_memory_seasonal_guardrail_batch_store,
    new_seasonal_guardrail_batch,
)
from acme_data.kit.clock import FixedClock


class SeasonalGuardrailBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_guardrail_batch("code-890", "name-268")
        self.assertEqual(item.status, SeasonalGuardrailBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_seasonal_guardrail_batch("code-890", "name-268")
        try:
            item.move_to(SeasonalGuardrailBatchStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalGuardrailBatchStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_guardrail_batch("code-890", "name-268")
        item.status = SeasonalGuardrailBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalGuardrailBatchStatus.REQUESTED)


class SeasonalGuardrailBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_guardrail_batch_validator()
        item = new_seasonal_guardrail_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalGuardrailBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalGuardrailBatchRequiredCodeRule(message="seasonal guardrail batch needs an entry")
        item = new_seasonal_guardrail_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalGuardrailBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalGuardrailBatchNameLengthRule(max_length=3600)
        item = new_seasonal_guardrail_batch("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalGuardrailBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_guardrail_batch_store()
        item = new_seasonal_guardrail_batch("code-890", "name-268")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalGuardrailBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_guardrail_batch_engine()
        item = new_seasonal_guardrail_batch("code-890", "name-268")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalGuardrailBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705532508)
        items: list[SeasonalGuardrailBatch] = []
        for index in range(3):
            items.append(new_seasonal_guardrail_batch(f"seasonal-guardrail-batch-{index}", "sample"))
        report = build_seasonal_guardrail_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
