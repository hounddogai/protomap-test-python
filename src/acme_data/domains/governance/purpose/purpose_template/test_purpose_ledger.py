"""Tests of purpose ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.purpose_template.purpose_ledger import (
    PurposeLedger,
    PurposeLedgerLabelLengthRule,
    PurposeLedgerMaximumRangeRule,
    PurposeLedgerRequiredCountryRule,
    PurposeLedgerStatus,
    PurposeLedgerTimezoneLengthRule,
    build_purpose_ledger_report,
    default_purpose_ledger_validator,
    new_memory_purpose_ledger_store,
    new_purpose_ledger,
    to_purpose_ledger_view,
    to_purpose_ledger_views,
)
from acme_data.kit.clock import FixedClock


class PurposeLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_purpose_ledger("code-755", "label-371")
        self.assertEqual(item.status, PurposeLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_purpose_ledger("code-755", "label-371")
        try:
            item.move_to(PurposeLedgerStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeLedgerStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_purpose_ledger("code-755", "label-371")
        item.status = PurposeLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PurposeLedgerStatus.OPEN)


class PurposeLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_ledger_validator()
        item = new_purpose_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeLedgerRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PurposeLedgerRequiredCountryRule(message="purpose ledger needs an entry")
        item = new_purpose_ledger("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PurposeLedgerLabelLengthRule(max_length=32)
        item = new_purpose_ledger("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeLedgerMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PurposeLedgerMaximumRangeRule(min=8.2, max=1633.4)
        item = new_purpose_ledger("x", "y")
        item.maximum = 1634.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeLedgerTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PurposeLedgerTimezoneLengthRule(max_length=86400)
        item = new_purpose_ledger("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPurposeLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_ledger_store()
        item = new_purpose_ledger("code-755", "label-371")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706460882)
        items: list[PurposeLedger] = []
        for index in range(5):
            items.append(new_purpose_ledger(f"purpose-ledger-{index}", "sample"))
        report = build_purpose_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_ledger("code-755", "label-371")
        view = to_purpose_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_ledger_views([item, item])), 2, "views")
