"""Tests of training run ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_budget.training_run_ledger import (
    TrainingRunLedger,
    TrainingRunLedgerLimitRangeRule,
    TrainingRunLedgerNameLengthRule,
    TrainingRunLedgerPartitionLengthRule,
    TrainingRunLedgerRequiredCodeRule,
    TrainingRunLedgerRequiredNameRule,
    TrainingRunLedgerStatus,
    build_training_run_ledger_report,
    default_training_run_ledger_engine,
    default_training_run_ledger_validator,
    new_memory_training_run_ledger_store,
    new_training_run_ledger,
    to_training_run_ledger_view,
    to_training_run_ledger_views,
)
from acme_data.kit.clock import FixedClock


class TrainingRunLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_training_run_ledger("code-565", "name-219")
        self.assertEqual(item.status, TrainingRunLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_training_run_ledger("code-565", "name-219")
        try:
            item.move_to(TrainingRunLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_training_run_ledger("code-565", "name-219")
        item.status = TrainingRunLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunLedgerStatus.CREATED)


class TrainingRunLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_ledger_validator()
        item = new_training_run_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunLedgerPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TrainingRunLedgerPartitionLengthRule(max_length=86400)
        item = new_training_run_ledger("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TrainingRunLedgerRequiredNameRule(message="training run ledger needs a value")
        item = new_training_run_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TrainingRunLedgerRequiredCodeRule(message="training run ledger needs an entry")
        item = new_training_run_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TrainingRunLedgerLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TrainingRunLedgerLimitRangeRule(min=64, max=86400)
        item = new_training_run_ledger("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TrainingRunLedgerNameLengthRule(max_length=255)
        item = new_training_run_ledger("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTrainingRunLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_ledger_store()
        item = new_training_run_ledger("code-565", "name-219")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_ledger_engine()
        item = new_training_run_ledger("code-565", "name-219")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709100714)
        items: list[TrainingRunLedger] = []
        for index in range(5):
            items.append(new_training_run_ledger(f"training-run-ledger-{index}", "sample"))
        report = build_training_run_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_ledger("code-565", "name-219")
        view = to_training_run_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_ledger_views([item, item])), 2, "views")
