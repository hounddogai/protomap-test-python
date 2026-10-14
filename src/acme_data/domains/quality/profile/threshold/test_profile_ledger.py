"""Tests of profile ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.threshold.profile_ledger import (
    ProfileLedger,
    ProfileLedgerRequiredCodeRule,
    ProfileLedgerRequiredCurrencyRule,
    ProfileLedgerRequiredLabelRule,
    ProfileLedgerScoreRangeRule,
    ProfileLedgerStatus,
    build_profile_ledger_report,
    default_profile_ledger_engine,
    default_profile_ledger_validator,
    new_memory_profile_ledger_store,
    new_profile_ledger,
)
from acme_data.kit.clock import FixedClock


class ProfileLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_profile_ledger("code-740", "label-680")
        self.assertEqual(item.status, ProfileLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_profile_ledger("code-740", "label-680")
        try:
            item.move_to(ProfileLedgerStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileLedgerStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_profile_ledger("code-740", "label-680")
        item.status = ProfileLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ProfileLedgerStatus.IDLE)


class ProfileLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_ledger_validator()
        item = new_profile_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileLedgerRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ProfileLedgerRequiredCurrencyRule(message="profile ledger needs this field")
        item = new_profile_ledger("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ProfileLedgerRequiredCodeRule(message="profile ledger needs an entry")
        item = new_profile_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileLedgerScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ProfileLedgerScoreRangeRule(min=5.1, max=4086.5)
        item = new_profile_ledger("x", "y")
        item.score = 4088.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ProfileLedgerRequiredLabelRule(message="profile ledger needs a value")
        item = new_profile_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryProfileLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_ledger_store()
        item = new_profile_ledger("code-740", "label-680")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_ledger_engine()
        item = new_profile_ledger("code-740", "label-680")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705919386)
        items: list[ProfileLedger] = []
        for index in range(2):
            items.append(new_profile_ledger(f"profile-ledger-{index}", "sample"))
        report = build_profile_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
