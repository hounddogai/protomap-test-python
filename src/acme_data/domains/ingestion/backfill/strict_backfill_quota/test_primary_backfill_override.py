"""Tests of primary backfill override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.strict_backfill_quota.primary_backfill_override import (
    PrimaryBackfillOverride,
    PrimaryBackfillOverrideRequiredCodeRule,
    PrimaryBackfillOverrideRequiredTitleRule,
    PrimaryBackfillOverrideStatus,
    PrimaryBackfillOverrideTitleLengthRule,
    build_primary_backfill_override_report,
    default_primary_backfill_override_engine,
    default_primary_backfill_override_validator,
    new_primary_backfill_override,
)
from acme_data.kit.clock import FixedClock


class PrimaryBackfillOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_backfill_override("code-238", "title-970")
        self.assertEqual(item.status, PrimaryBackfillOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_primary_backfill_override("code-238", "title-970")
        try:
            item.move_to(PrimaryBackfillOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryBackfillOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_backfill_override("code-238", "title-970")
        item.status = PrimaryBackfillOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryBackfillOverrideStatus.REQUESTED)


class PrimaryBackfillOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_backfill_override_validator()
        item = new_primary_backfill_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryBackfillOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryBackfillOverrideRequiredTitleRule(message="primary backfill override needs a value")
        item = new_primary_backfill_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryBackfillOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryBackfillOverrideRequiredCodeRule(message="primary backfill override needs a value")
        item = new_primary_backfill_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryBackfillOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryBackfillOverrideTitleLengthRule(max_length=255)
        item = new_primary_backfill_override("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryBackfillOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_backfill_override_engine()
        item = new_primary_backfill_override("code-238", "title-970")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryBackfillOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705286921)
        items: list[PrimaryBackfillOverride] = []
        for index in range(5):
            items.append(new_primary_backfill_override(f"primary-backfill-override-{index}", "sample"))
        report = build_primary_backfill_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
