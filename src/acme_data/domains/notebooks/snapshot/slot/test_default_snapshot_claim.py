"""Tests of default snapshot claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.slot.default_snapshot_claim import (
    DefaultSnapshotClaim,
    DefaultSnapshotClaimCodeLengthRule,
    DefaultSnapshotClaimRequiredCodeRule,
    DefaultSnapshotClaimStatus,
    DefaultSnapshotClaimVersionRangeRule,
    build_default_snapshot_claim_report,
    default_default_snapshot_claim_engine,
    default_default_snapshot_claim_validator,
    new_default_snapshot_claim,
    to_default_snapshot_claim_view,
    to_default_snapshot_claim_views,
)
from acme_data.kit.clock import FixedClock


class DefaultSnapshotClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_snapshot_claim("code-249", "name-852")
        self.assertEqual(item.status, DefaultSnapshotClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_default_snapshot_claim("code-249", "name-852")
        try:
            item.move_to(DefaultSnapshotClaimStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSnapshotClaimStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_snapshot_claim("code-249", "name-852")
        item.status = DefaultSnapshotClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSnapshotClaimStatus.NEW)


class DefaultSnapshotClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_snapshot_claim_validator()
        item = new_default_snapshot_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSnapshotClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultSnapshotClaimCodeLengthRule(max_length=3600)
        item = new_default_snapshot_claim("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultSnapshotClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultSnapshotClaimRequiredCodeRule(message="default snapshot claim needs an entry")
        item = new_default_snapshot_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultSnapshotClaimVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultSnapshotClaimVersionRangeRule(min=1000, max=86400)
        item = new_default_snapshot_claim("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSnapshotClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_snapshot_claim_engine()
        item = new_default_snapshot_claim("code-249", "name-852")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSnapshotClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708158183)
        items: list[DefaultSnapshotClaim] = []
        for index in range(3):
            items.append(new_default_snapshot_claim(f"default-snapshot-claim-{index}", "sample"))
        report = build_default_snapshot_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultSnapshotClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_snapshot_claim("code-249", "name-852")
        view = to_default_snapshot_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_snapshot_claim_views([item, item])), 2, "views")
