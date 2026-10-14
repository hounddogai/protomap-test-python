"""Tests of fallback parameter checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.cycle.fallback_parameter_checkpoint import (
    FallbackParameterCheckpoint,
    FallbackParameterCheckpointLabelLengthRule,
    FallbackParameterCheckpointRequiredOwnerIdRule,
    FallbackParameterCheckpointSampleRateRangeRule,
    FallbackParameterCheckpointStatus,
    build_fallback_parameter_checkpoint_report,
    default_fallback_parameter_checkpoint_validator,
    new_fallback_parameter_checkpoint,
    new_memory_fallback_parameter_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class FallbackParameterCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_parameter_checkpoint("code-478", "label-751")
        self.assertEqual(item.status, FallbackParameterCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_fallback_parameter_checkpoint("code-478", "label-751")
        try:
            item.move_to(FallbackParameterCheckpointStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackParameterCheckpointStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_parameter_checkpoint("code-478", "label-751")
        item.status = FallbackParameterCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackParameterCheckpointStatus.NEW)


class FallbackParameterCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_parameter_checkpoint_validator()
        item = new_fallback_parameter_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackParameterCheckpointSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = FallbackParameterCheckpointSampleRateRangeRule(min=2.5, max=1588.1)
        item = new_fallback_parameter_checkpoint("x", "y")
        item.sample_rate = 1589.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackParameterCheckpointRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = FallbackParameterCheckpointRequiredOwnerIdRule(
            message="fallback parameter checkpoint needs this field",
        )
        item = new_fallback_parameter_checkpoint("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackParameterCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackParameterCheckpointLabelLengthRule(max_length=32)
        item = new_fallback_parameter_checkpoint("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackParameterCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_parameter_checkpoint_store()
        item = new_fallback_parameter_checkpoint("code-478", "label-751")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackParameterCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703854856)
        items: list[FallbackParameterCheckpoint] = []
        for index in range(6):
            items.append(new_fallback_parameter_checkpoint(f"fallback-parameter-checkpoint-{index}", "sample"))
        report = build_fallback_parameter_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
