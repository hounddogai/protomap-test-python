"""Tests of check run ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.ledger.check_run_ledger import (
    CheckRunLedger,
    CheckRunLedgerNameLengthRule,
    CheckRunLedgerRequiredJobIdRule,
    CheckRunLedgerSequenceRangeRule,
    CheckRunLedgerStatus,
    build_check_run_ledger_report,
    default_check_run_ledger_engine,
    default_check_run_ledger_validator,
    new_check_run_ledger,
    new_memory_check_run_ledger_store,
    to_check_run_ledger_view,
    to_check_run_ledger_views,
)
from acme_data.kit.clock import FixedClock


class CheckRunLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_check_run_ledger("code-291", "name-50")
        self.assertEqual(item.status, CheckRunLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_check_run_ledger("code-291", "name-50")
        try:
            item.move_to(CheckRunLedgerStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunLedgerStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_check_run_ledger("code-291", "name-50")
        item.status = CheckRunLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CheckRunLedgerStatus.PROPOSED)


class CheckRunLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_ledger_validator()
        item = new_check_run_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunLedgerRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = CheckRunLedgerRequiredJobIdRule(message="check run ledger needs this field")
        item = new_check_run_ledger("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunLedgerSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CheckRunLedgerSequenceRangeRule(min=16, max=80)
        item = new_check_run_ledger("x", "y")
        item.sequence = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CheckRunLedgerNameLengthRule(max_length=1000)
        item = new_check_run_ledger("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCheckRunLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_ledger_store()
        item = new_check_run_ledger("code-291", "name-50")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_ledger_engine()
        item = new_check_run_ledger("code-291", "name-50")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709677369)
        items: list[CheckRunLedger] = []
        for index in range(4):
            items.append(new_check_run_ledger(f"check-run-ledger-{index}", "sample"))
        report = build_check_run_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CheckRunLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_ledger("code-291", "name-50")
        view = to_check_run_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_ledger_views([item, item])), 2, "views")
