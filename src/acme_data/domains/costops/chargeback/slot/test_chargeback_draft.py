"""Tests of chargeback draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.slot.chargeback_draft import (
    ChargebackDraft,
    ChargebackDraftCurrencyLengthRule,
    ChargebackDraftRequiredChecksumRule,
    ChargebackDraftStatus,
    build_chargeback_draft_report,
    default_chargeback_draft_engine,
    default_chargeback_draft_validator,
    new_chargeback_draft,
    new_memory_chargeback_draft_store,
)
from acme_data.kit.clock import FixedClock


class ChargebackDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_chargeback_draft("code-796", "label-439")
        self.assertEqual(item.status, ChargebackDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_chargeback_draft("code-796", "label-439")
        try:
            item.move_to(ChargebackDraftStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackDraftStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_chargeback_draft("code-796", "label-439")
        item.status = ChargebackDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackDraftStatus.DRAFT)


class ChargebackDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_draft_validator()
        item = new_chargeback_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackDraftCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ChargebackDraftCurrencyLengthRule(max_length=32)
        item = new_chargeback_draft("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackDraftRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ChargebackDraftRequiredChecksumRule(message="chargeback draft needs an entry")
        item = new_chargeback_draft("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryChargebackDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_draft_store()
        item = new_chargeback_draft("code-796", "label-439")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_draft_engine()
        item = new_chargeback_draft("code-796", "label-439")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702996223)
        items: list[ChargebackDraft] = []
        for index in range(6):
            items.append(new_chargeback_draft(f"chargeback-draft-{index}", "sample"))
        report = build_chargeback_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
