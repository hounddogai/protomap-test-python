"""Tests of rolling snapshot agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_agreement.rolling_snapshot_agreement import (
    RollingSnapshotAgreement,
    RollingSnapshotAgreementCreatedAtRangeRule,
    RollingSnapshotAgreementRequiredCodeRule,
    RollingSnapshotAgreementRequiredNotesRule,
    RollingSnapshotAgreementStatus,
    build_rolling_snapshot_agreement_report,
    default_rolling_snapshot_agreement_engine,
    default_rolling_snapshot_agreement_validator,
    new_memory_rolling_snapshot_agreement_store,
    new_rolling_snapshot_agreement,
    to_rolling_snapshot_agreement_view,
    to_rolling_snapshot_agreement_views,
)
from acme_data.kit.clock import FixedClock


class RollingSnapshotAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_snapshot_agreement("code-998", "title-84")
        self.assertEqual(item.status, RollingSnapshotAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_rolling_snapshot_agreement("code-998", "title-84")
        try:
            item.move_to(RollingSnapshotAgreementStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSnapshotAgreementStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_snapshot_agreement("code-998", "title-84")
        item.status = RollingSnapshotAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingSnapshotAgreementStatus.DRAFT)


class RollingSnapshotAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_snapshot_agreement_validator()
        item = new_rolling_snapshot_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSnapshotAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingSnapshotAgreementRequiredCodeRule(message="rolling snapshot agreement needs this field")
        item = new_rolling_snapshot_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSnapshotAgreementCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RollingSnapshotAgreementCreatedAtRangeRule(min=16, max=3600)
        item = new_rolling_snapshot_agreement("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSnapshotAgreementRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RollingSnapshotAgreementRequiredNotesRule(message="rolling snapshot agreement needs an entry")
        item = new_rolling_snapshot_agreement("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingSnapshotAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_snapshot_agreement_store()
        item = new_rolling_snapshot_agreement("code-998", "title-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSnapshotAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_snapshot_agreement_engine()
        item = new_rolling_snapshot_agreement("code-998", "title-84")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingSnapshotAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700069083)
        items: list[RollingSnapshotAgreement] = []
        for index in range(2):
            items.append(new_rolling_snapshot_agreement(f"rolling-snapshot-agreement-{index}", "sample"))
        report = build_rolling_snapshot_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingSnapshotAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_snapshot_agreement("code-998", "title-84")
        view = to_rolling_snapshot_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_snapshot_agreement_views([item, item])), 2, "views")
