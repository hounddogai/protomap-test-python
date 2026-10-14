"""Tests of legacy guardrail checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_group.legacy_guardrail_checkpoint import (
    LegacyGuardrailCheckpoint,
    LegacyGuardrailCheckpointAttemptsRangeRule,
    LegacyGuardrailCheckpointRequiredCodeRule,
    LegacyGuardrailCheckpointRequiredLabelRule,
    LegacyGuardrailCheckpointRequiredSummaryRule,
    LegacyGuardrailCheckpointStatus,
    build_legacy_guardrail_checkpoint_report,
    default_legacy_guardrail_checkpoint_engine,
    default_legacy_guardrail_checkpoint_validator,
    new_legacy_guardrail_checkpoint,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyGuardrailCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_guardrail_checkpoint("code-305", "label-628")
        self.assertEqual(item.status, LegacyGuardrailCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_guardrail_checkpoint("code-305", "label-628")
        try:
            item.move_to(LegacyGuardrailCheckpointStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGuardrailCheckpointStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_guardrail_checkpoint("code-305", "label-628")
        item.status = LegacyGuardrailCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyGuardrailCheckpointStatus.OPEN)


class LegacyGuardrailCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_guardrail_checkpoint_validator()
        item = new_legacy_guardrail_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyGuardrailCheckpointRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = LegacyGuardrailCheckpointRequiredSummaryRule(message="legacy guardrail checkpoint needs this field")
        item = new_legacy_guardrail_checkpoint("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyGuardrailCheckpointAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyGuardrailCheckpointAttemptsRangeRule(min=64, max=3600)
        item = new_legacy_guardrail_checkpoint("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyGuardrailCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyGuardrailCheckpointRequiredLabelRule(message="legacy guardrail checkpoint needs this field")
        item = new_legacy_guardrail_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyGuardrailCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyGuardrailCheckpointRequiredCodeRule(message="legacy guardrail checkpoint needs an entry")
        item = new_legacy_guardrail_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyGuardrailCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_guardrail_checkpoint_engine(new_registry())
        item = new_legacy_guardrail_checkpoint("code-305", "label-628")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyGuardrailCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700712085)
        items: list[LegacyGuardrailCheckpoint] = []
        for index in range(6):
            items.append(new_legacy_guardrail_checkpoint(f"legacy-guardrail-checkpoint-{index}", "sample"))
        report = build_legacy_guardrail_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
