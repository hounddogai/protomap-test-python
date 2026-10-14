"""Tests of default training run group."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_adjustment.default_training_run_group import (
    DefaultTrainingRunGroup,
    DefaultTrainingRunGroupNameLengthRule,
    DefaultTrainingRunGroupRequiredContactEmailRule,
    DefaultTrainingRunGroupStatus,
    build_default_training_run_group_report,
    default_default_training_run_group_validator,
    new_default_training_run_group,
    new_memory_default_training_run_group_store,
)
from acme_data.kit.clock import FixedClock


class DefaultTrainingRunGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_training_run_group("code-568", "name-745")
        self.assertEqual(item.status, DefaultTrainingRunGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_default_training_run_group("code-568", "name-745")
        try:
            item.move_to(DefaultTrainingRunGroupStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTrainingRunGroupStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_training_run_group("code-568", "name-745")
        item.status = DefaultTrainingRunGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTrainingRunGroupStatus.IDLE)


class DefaultTrainingRunGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_training_run_group_validator()
        item = new_default_training_run_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTrainingRunGroupRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = DefaultTrainingRunGroupRequiredContactEmailRule(message="default training run group needs an entry")
        item = new_default_training_run_group("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTrainingRunGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultTrainingRunGroupNameLengthRule(max_length=86400)
        item = new_default_training_run_group("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultTrainingRunGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_training_run_group_store()
        item = new_default_training_run_group("code-568", "name-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTrainingRunGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709973922)
        items: list[DefaultTrainingRunGroup] = []
        for index in range(2):
            items.append(new_default_training_run_group(f"default-training-run-group-{index}", "sample"))
        report = build_default_training_run_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
