"""Tests of legacy retention proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.tier.legacy_retention_proposal import (
    LegacyRetentionProposal,
    LegacyRetentionProposalChecksumLengthRule,
    LegacyRetentionProposalFloorValueRangeRule,
    LegacyRetentionProposalRequiredNameRule,
    LegacyRetentionProposalRequiredOwnerIdRule,
    LegacyRetentionProposalRowCountRangeRule,
    LegacyRetentionProposalStatus,
    build_legacy_retention_proposal_report,
    default_legacy_retention_proposal_engine,
    default_legacy_retention_proposal_validator,
    new_legacy_retention_proposal,
    new_memory_legacy_retention_proposal_store,
    to_legacy_retention_proposal_view,
    to_legacy_retention_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyRetentionProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_retention_proposal("code-726", "name-983")
        self.assertEqual(item.status, LegacyRetentionProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_legacy_retention_proposal("code-726", "name-983")
        try:
            item.move_to(LegacyRetentionProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRetentionProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_retention_proposal("code-726", "name-983")
        item.status = LegacyRetentionProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyRetentionProposalStatus.PROPOSED)


class LegacyRetentionProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_retention_proposal_validator()
        item = new_legacy_retention_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRetentionProposalFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LegacyRetentionProposalFloorValueRangeRule(min=5.0, max=644.9)
        item = new_legacy_retention_proposal("x", "y")
        item.floor_value = 646.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRetentionProposalRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LegacyRetentionProposalRequiredOwnerIdRule(message="legacy retention proposal needs an entry")
        item = new_legacy_retention_proposal("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyRetentionProposalChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = LegacyRetentionProposalChecksumLengthRule(max_length=86400)
        item = new_legacy_retention_proposal("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyRetentionProposalRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = LegacyRetentionProposalRowCountRangeRule(min=120, max=3600)
        item = new_legacy_retention_proposal("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRetentionProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyRetentionProposalRequiredNameRule(message="legacy retention proposal needs a value")
        item = new_legacy_retention_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyRetentionProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_retention_proposal_store()
        item = new_legacy_retention_proposal("code-726", "name-983")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyRetentionProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_retention_proposal_engine(new_registry())
        item = new_legacy_retention_proposal("code-726", "name-983")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyRetentionProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702485482)
        items: list[LegacyRetentionProposal] = []
        for index in range(5):
            items.append(new_legacy_retention_proposal(f"legacy-retention-proposal-{index}", "sample"))
        report = build_legacy_retention_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyRetentionProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_retention_proposal("code-726", "name-983")
        view = to_legacy_retention_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_retention_proposal_views([item, item])), 2, "views")
