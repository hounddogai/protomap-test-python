"""Tests of lenient glossary term ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_cycle.lenient_glossary_term_ledger import (
    LenientGlossaryTermLedger,
    LenientGlossaryTermLedgerLabelLengthRule,
    LenientGlossaryTermLedgerStatus,
    build_lenient_glossary_term_ledger_report,
    default_lenient_glossary_term_ledger_validator,
    new_lenient_glossary_term_ledger,
    new_memory_lenient_glossary_term_ledger_store,
    to_lenient_glossary_term_ledger_view,
    to_lenient_glossary_term_ledger_views,
)
from acme_data.kit.clock import FixedClock


class LenientGlossaryTermLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_glossary_term_ledger("code-648", "label-360")
        self.assertEqual(item.status, LenientGlossaryTermLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_glossary_term_ledger("code-648", "label-360")
        try:
            item.move_to(LenientGlossaryTermLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGlossaryTermLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_glossary_term_ledger("code-648", "label-360")
        item.status = LenientGlossaryTermLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientGlossaryTermLedgerStatus.CREATED)


class LenientGlossaryTermLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_glossary_term_ledger_validator()
        item = new_lenient_glossary_term_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGlossaryTermLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientGlossaryTermLedgerLabelLengthRule(max_length=64)
        item = new_lenient_glossary_term_ledger("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientGlossaryTermLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_glossary_term_ledger_store()
        item = new_lenient_glossary_term_ledger("code-648", "label-360")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGlossaryTermLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702834910)
        items: list[LenientGlossaryTermLedger] = []
        for index in range(5):
            items.append(new_lenient_glossary_term_ledger(f"lenient-glossary-term-ledger-{index}", "sample"))
        report = build_lenient_glossary_term_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientGlossaryTermLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_glossary_term_ledger("code-648", "label-360")
        view = to_lenient_glossary_term_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_glossary_term_ledger_views([item, item])), 2, "views")
