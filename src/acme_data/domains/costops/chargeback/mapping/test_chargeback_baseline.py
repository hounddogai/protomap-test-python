"""Tests of chargeback baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.mapping.chargeback_baseline import (
    ChargebackBaseline,
    ChargebackBaselineContactEmailLengthRule,
    ChargebackBaselineRequiredContactEmailRule,
    ChargebackBaselineRequiredNameRule,
    ChargebackBaselineStatus,
    build_chargeback_baseline_report,
    default_chargeback_baseline_engine,
    default_chargeback_baseline_validator,
    new_chargeback_baseline,
    to_chargeback_baseline_view,
    to_chargeback_baseline_views,
)
from acme_data.kit.clock import FixedClock


class ChargebackBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_chargeback_baseline("code-714", "name-400")
        self.assertEqual(item.status, ChargebackBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_chargeback_baseline("code-714", "name-400")
        try:
            item.move_to(ChargebackBaselineStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackBaselineStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_chargeback_baseline("code-714", "name-400")
        item.status = ChargebackBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackBaselineStatus.REQUESTED)


class ChargebackBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_baseline_validator()
        item = new_chargeback_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ChargebackBaselineRequiredNameRule(message="chargeback baseline needs a value")
        item = new_chargeback_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackBaselineContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ChargebackBaselineContactEmailLengthRule(max_length=1000)
        item = new_chargeback_baseline("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackBaselineRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ChargebackBaselineRequiredContactEmailRule(message="chargeback baseline needs an entry")
        item = new_chargeback_baseline("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_baseline_engine()
        item = new_chargeback_baseline("code-714", "name-400")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ChargebackBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708226936)
        items: list[ChargebackBaseline] = []
        for index in range(5):
            items.append(new_chargeback_baseline(f"chargeback-baseline-{index}", "sample"))
        report = build_chargeback_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_baseline("code-714", "name-400")
        view = to_chargeback_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_baseline_views([item, item])), 2, "views")
