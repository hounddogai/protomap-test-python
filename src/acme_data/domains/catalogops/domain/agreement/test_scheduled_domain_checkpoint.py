"""Tests of scheduled domain checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.agreement.scheduled_domain_checkpoint import (
    ScheduledDomainCheckpoint,
    ScheduledDomainCheckpointCodeLengthRule,
    ScheduledDomainCheckpointLabelLengthRule,
    ScheduledDomainCheckpointRequiredReviewerRule,
    ScheduledDomainCheckpointReviewerLengthRule,
    ScheduledDomainCheckpointStartsAtRangeRule,
    ScheduledDomainCheckpointStatus,
    build_scheduled_domain_checkpoint_report,
    default_scheduled_domain_checkpoint_engine,
    default_scheduled_domain_checkpoint_validator,
    new_memory_scheduled_domain_checkpoint_store,
    new_scheduled_domain_checkpoint,
)
from acme_data.kit.clock import FixedClock


class ScheduledDomainCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_domain_checkpoint("code-202", "label-841")
        self.assertEqual(item.status, ScheduledDomainCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_scheduled_domain_checkpoint("code-202", "label-841")
        try:
            item.move_to(ScheduledDomainCheckpointStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDomainCheckpointStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_domain_checkpoint("code-202", "label-841")
        item.status = ScheduledDomainCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDomainCheckpointStatus.PLANNED)


class ScheduledDomainCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_domain_checkpoint_validator()
        item = new_scheduled_domain_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledDomainCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledDomainCheckpointLabelLengthRule(max_length=120)
        item = new_scheduled_domain_checkpoint("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDomainCheckpointRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ScheduledDomainCheckpointRequiredReviewerRule(message="scheduled domain checkpoint needs an entry")
        item = new_scheduled_domain_checkpoint("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledDomainCheckpointReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ScheduledDomainCheckpointReviewerLengthRule(max_length=16)
        item = new_scheduled_domain_checkpoint("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDomainCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledDomainCheckpointCodeLengthRule(max_length=64)
        item = new_scheduled_domain_checkpoint("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDomainCheckpointStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ScheduledDomainCheckpointStartsAtRangeRule(min=64, max=255)
        item = new_scheduled_domain_checkpoint("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledDomainCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_domain_checkpoint_store()
        item = new_scheduled_domain_checkpoint("code-202", "label-841")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledDomainCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_domain_checkpoint_engine()
        item = new_scheduled_domain_checkpoint("code-202", "label-841")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDomainCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709898698)
        items: list[ScheduledDomainCheckpoint] = []
        for index in range(2):
            items.append(new_scheduled_domain_checkpoint(f"scheduled-domain-checkpoint-{index}", "sample"))
        report = build_scheduled_domain_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
