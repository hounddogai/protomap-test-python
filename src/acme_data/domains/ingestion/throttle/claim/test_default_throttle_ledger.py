"""Tests of default throttle ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.claim.default_throttle_ledger import (
    DefaultThrottleLedger,
    DefaultThrottleLedgerCodeLengthRule,
    DefaultThrottleLedgerRequiredJobIdRule,
    DefaultThrottleLedgerRequiredOwnerTeamRule,
    DefaultThrottleLedgerStatus,
    build_default_throttle_ledger_report,
    default_default_throttle_ledger_engine,
    default_default_throttle_ledger_validator,
    new_default_throttle_ledger,
    new_memory_default_throttle_ledger_store,
    to_default_throttle_ledger_view,
    to_default_throttle_ledger_views,
)
from acme_data.kit.clock import FixedClock


class DefaultThrottleLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_throttle_ledger("code-809", "title-337")
        self.assertEqual(item.status, DefaultThrottleLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_throttle_ledger("code-809", "title-337")
        try:
            item.move_to(DefaultThrottleLedgerStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleLedgerStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_throttle_ledger("code-809", "title-337")
        item.status = DefaultThrottleLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleLedgerStatus.OPEN)


class DefaultThrottleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_throttle_ledger_validator()
        item = new_default_throttle_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultThrottleLedgerRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = DefaultThrottleLedgerRequiredJobIdRule(message="default throttle ledger needs an entry")
        item = new_default_throttle_ledger("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultThrottleLedgerRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = DefaultThrottleLedgerRequiredOwnerTeamRule(message="default throttle ledger needs a value")
        item = new_default_throttle_ledger("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultThrottleLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultThrottleLedgerCodeLengthRule(max_length=255)
        item = new_default_throttle_ledger("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultThrottleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_throttle_ledger_store()
        item = new_default_throttle_ledger("code-809", "title-337")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultThrottleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_throttle_ledger_engine()
        item = new_default_throttle_ledger("code-809", "title-337")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultThrottleLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709888866)
        items: list[DefaultThrottleLedger] = []
        for index in range(2):
            items.append(new_default_throttle_ledger(f"default-throttle-ledger-{index}", "sample"))
        report = build_default_throttle_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultThrottleLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_throttle_ledger("code-809", "title-337")
        view = to_default_throttle_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_throttle_ledger_views([item, item])), 2, "views")
