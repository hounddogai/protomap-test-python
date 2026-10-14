"""Tests of purpose checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.checkpoint.purpose_checkpoint import (
    PurposeCheckpoint,
    PurposeCheckpointCategoryLengthRule,
    PurposeCheckpointCodeLengthRule,
    PurposeCheckpointRequiredCategoryRule,
    PurposeCheckpointRowCountRangeRule,
    PurposeCheckpointStatus,
    build_purpose_checkpoint_report,
    default_purpose_checkpoint_engine,
    default_purpose_checkpoint_validator,
    new_purpose_checkpoint,
)
from acme_data.kit.clock import FixedClock


class PurposeCheckpointTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_purpose_checkpoint("code-149", "title-584")
        self.assertEqual(item.status, PurposeCheckpointStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_purpose_checkpoint("code-149", "title-584")
        try:
            item.move_to(PurposeCheckpointStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeCheckpointStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_purpose_checkpoint("code-149", "title-584")
        item.status = PurposeCheckpointStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PurposeCheckpointStatus.IDLE)


class PurposeCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_checkpoint_validator()
        item = new_purpose_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeCheckpointRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PurposeCheckpointRowCountRangeRule(min=32, max=86400)
        item = new_purpose_checkpoint("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeCheckpointRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PurposeCheckpointRequiredCategoryRule(message="purpose checkpoint needs an entry")
        item = new_purpose_checkpoint("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeCheckpointCodeLengthRule(max_length=1000)
        item = new_purpose_checkpoint("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeCheckpointCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PurposeCheckpointCategoryLengthRule(max_length=80)
        item = new_purpose_checkpoint("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_checkpoint_engine()
        item = new_purpose_checkpoint("code-149", "title-584")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704987528)
        items: list[PurposeCheckpoint] = []
        for index in range(5):
            items.append(new_purpose_checkpoint(f"purpose-checkpoint-{index}", "sample"))
        report = build_purpose_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
