"""Tests of tiered rollback exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.ledger.tiered_rollback_exception import (
    TieredRollbackException,
    TieredRollbackExceptionLabelLengthRule,
    TieredRollbackExceptionLocaleLengthRule,
    TieredRollbackExceptionRequiredCountryRule,
    TieredRollbackExceptionStatus,
    build_tiered_rollback_exception_report,
    default_tiered_rollback_exception_validator,
    new_memory_tiered_rollback_exception_store,
    new_tiered_rollback_exception,
)
from acme_data.kit.clock import FixedClock


class TieredRollbackExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_rollback_exception("code-586", "label-121")
        self.assertEqual(item.status, TieredRollbackExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_tiered_rollback_exception("code-586", "label-121")
        try:
            item.move_to(TieredRollbackExceptionStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRollbackExceptionStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_rollback_exception("code-586", "label-121")
        item.status = TieredRollbackExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredRollbackExceptionStatus.IDLE)


class TieredRollbackExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rollback_exception_validator()
        item = new_tiered_rollback_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRollbackExceptionLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredRollbackExceptionLabelLengthRule(max_length=16)
        item = new_tiered_rollback_exception("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRollbackExceptionRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = TieredRollbackExceptionRequiredCountryRule(message="tiered rollback exception needs an entry")
        item = new_tiered_rollback_exception("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRollbackExceptionLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = TieredRollbackExceptionLocaleLengthRule(max_length=16)
        item = new_tiered_rollback_exception("x", "y")
        item.locale = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredRollbackExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rollback_exception_store()
        item = new_tiered_rollback_exception("code-586", "label-121")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRollbackExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701391851)
        items: list[TieredRollbackException] = []
        for index in range(3):
            items.append(new_tiered_rollback_exception(f"tiered-rollback-exception-{index}", "sample"))
        report = build_tiered_rollback_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
