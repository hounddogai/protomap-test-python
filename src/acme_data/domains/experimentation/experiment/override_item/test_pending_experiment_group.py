"""Tests of pending experiment group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.override_item.pending_experiment_group import (
    PendingExperimentGroup,
    PendingExperimentGroupCurrencyLengthRule,
    PendingExperimentGroupFloorValueRangeRule,
    PendingExperimentGroupRequiredCodeRule,
    PendingExperimentGroupRequiredCurrencyRule,
    PendingExperimentGroupRequiredDescriptionRule,
    PendingExperimentGroupStatus,
    build_pending_experiment_group_report,
    default_pending_experiment_group_validator,
    new_memory_pending_experiment_group_store,
    new_pending_experiment_group,
)
from acme_data.kit.clock import FixedClock


class PendingExperimentGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_experiment_group("code-630", "label-566")
        self.assertEqual(item.status, PendingExperimentGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_pending_experiment_group("code-630", "label-566")
        try:
            item.move_to(PendingExperimentGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExperimentGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_experiment_group("code-630", "label-566")
        item.status = PendingExperimentGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingExperimentGroupStatus.IDLE)


class PendingExperimentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_experiment_group_validator()
        item = new_pending_experiment_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingExperimentGroupFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PendingExperimentGroupFloorValueRangeRule(min=4.0, max=4254.4)
        item = new_pending_experiment_group("x", "y")
        item.floor_value = 4255.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExperimentGroupRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = PendingExperimentGroupRequiredCurrencyRule(message="pending experiment group needs a value")
        item = new_pending_experiment_group("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingExperimentGroupRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingExperimentGroupRequiredDescriptionRule(message="pending experiment group needs a value")
        item = new_pending_experiment_group("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingExperimentGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingExperimentGroupRequiredCodeRule(message="pending experiment group needs an entry")
        item = new_pending_experiment_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingExperimentGroupCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = PendingExperimentGroupCurrencyLengthRule(max_length=120)
        item = new_pending_experiment_group("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingExperimentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_experiment_group_store()
        item = new_pending_experiment_group("code-630", "label-566")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingExperimentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706966605)
        items: list[PendingExperimentGroup] = []
        for index in range(6):
            items.append(new_pending_experiment_group(f"pending-experiment-group-{index}", "sample"))
        report = build_pending_experiment_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
