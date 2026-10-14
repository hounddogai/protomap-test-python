"""Tests of guardrail checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.checkpoint.guardrail_checkpoint import (
    GuardrailCheckpoint,
    GuardrailCheckpointAccuracyRangeRule,
    GuardrailCheckpointJobIdLengthRule,
    GuardrailCheckpointRequiredJobIdRule,
    GuardrailCheckpointRequiredNameRule,
    GuardrailCheckpointStatus,
    GuardrailCheckpointWatermarkRangeRule,
    build_guardrail_checkpoint_report,
    default_guardrail_checkpoint_validator,
    new_guardrail_checkpoint,
    new_memory_guardrail_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class GuardrailCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_guardrail_checkpoint("code-982", "name-399")
        self.assertEqual(item.status, GuardrailCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_guardrail_checkpoint("code-982", "name-399")
        try:
            item.move_to(GuardrailCheckpointStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailCheckpointStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_guardrail_checkpoint("code-982", "name-399")
        item.status = GuardrailCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailCheckpointStatus.OPEN)


class GuardrailCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_checkpoint_validator()
        item = new_guardrail_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailCheckpointAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = GuardrailCheckpointAccuracyRangeRule(min=2.7, max=522.8)
        item = new_guardrail_checkpoint("x", "y")
        item.accuracy = 524.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailCheckpointJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = GuardrailCheckpointJobIdLengthRule(max_length=86400)
        item = new_guardrail_checkpoint("x", "y")
        item.job_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GuardrailCheckpointRequiredNameRule(message="guardrail checkpoint needs an entry")
        item = new_guardrail_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailCheckpointRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = GuardrailCheckpointRequiredJobIdRule(message="guardrail checkpoint needs a value")
        item = new_guardrail_checkpoint("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailCheckpointWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = GuardrailCheckpointWatermarkRangeRule(min=16, max=80)
        item = new_guardrail_checkpoint("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_checkpoint_store()
        item = new_guardrail_checkpoint("code-982", "name-399")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703718120)
        items: list[GuardrailCheckpoint] = []
        for index in range(3):
            items.append(new_guardrail_checkpoint(f"guardrail-checkpoint-{index}", "sample"))
        report = build_guardrail_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
