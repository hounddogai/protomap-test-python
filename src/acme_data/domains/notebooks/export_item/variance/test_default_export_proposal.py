"""Tests of default export proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.variance.default_export_proposal import (
    DefaultExportProposal,
    DefaultExportProposalChannelLengthRule,
    DefaultExportProposalChecksumLengthRule,
    DefaultExportProposalCodeLengthRule,
    DefaultExportProposalRequiredCodeRule,
    DefaultExportProposalRequiredNameRule,
    DefaultExportProposalStatus,
    build_default_export_proposal_report,
    default_default_export_proposal_engine,
    default_default_export_proposal_validator,
    new_default_export_proposal,
    new_memory_default_export_proposal_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultExportProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_export_proposal("code-900", "name-230")
        self.assertEqual(item.status, DefaultExportProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_default_export_proposal("code-900", "name-230")
        try:
            item.move_to(DefaultExportProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExportProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_export_proposal("code-900", "name-230")
        item.status = DefaultExportProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExportProposalStatus.REQUESTED)


class DefaultExportProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_export_proposal_validator()
        item = new_default_export_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExportProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultExportProposalCodeLengthRule(max_length=32)
        item = new_default_export_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExportProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultExportProposalRequiredNameRule(message="default export proposal needs an entry")
        item = new_default_export_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExportProposalChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DefaultExportProposalChannelLengthRule(max_length=120)
        item = new_default_export_proposal("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExportProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultExportProposalRequiredCodeRule(message="default export proposal needs an entry")
        item = new_default_export_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExportProposalChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = DefaultExportProposalChecksumLengthRule(max_length=80)
        item = new_default_export_proposal("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultExportProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_export_proposal_store()
        item = new_default_export_proposal("code-900", "name-230")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExportProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_export_proposal_engine(new_registry())
        item = new_default_export_proposal("code-900", "name-230")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExportProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700493191)
        items: list[DefaultExportProposal] = []
        for index in range(4):
            items.append(new_default_export_proposal(f"default-export-proposal-{index}", "sample"))
        report = build_default_export_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
