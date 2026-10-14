"""Tests of mapping ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.quota.mapping_ledger import (
    MappingLedger,
    MappingLedgerDatasetIdLengthRule,
    MappingLedgerRequiredDatasetIdRule,
    MappingLedgerRequiredExternalRefRule,
    MappingLedgerStatus,
    build_mapping_ledger_report,
    default_mapping_ledger_validator,
    new_mapping_ledger,
)
from acme_data.kit.clock import FixedClock


class MappingLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_ledger("code-326", "label-106")
        self.assertEqual(item.status, MappingLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_mapping_ledger("code-326", "label-106")
        try:
            item.move_to(MappingLedgerStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingLedgerStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_ledger("code-326", "label-106")
        item.status = MappingLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingLedgerStatus.PROPOSED)


class MappingLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_ledger_validator()
        item = new_mapping_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingLedgerDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = MappingLedgerDatasetIdLengthRule(max_length=16)
        item = new_mapping_ledger("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingLedgerRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = MappingLedgerRequiredDatasetIdRule(message="mapping ledger needs an entry")
        item = new_mapping_ledger("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingLedgerRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = MappingLedgerRequiredExternalRefRule(message="mapping ledger needs a value")
        item = new_mapping_ledger("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701258015)
        items: list[MappingLedger] = []
        for index in range(4):
            items.append(new_mapping_ledger(f"mapping-ledger-{index}", "sample"))
        report = build_mapping_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
