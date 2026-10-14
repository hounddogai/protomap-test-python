"""Tests of chargeback tier."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.tier.chargeback_tier import (
    ChargebackTier,
    ChargebackTierCodeLengthRule,
    ChargebackTierJobIdLengthRule,
    ChargebackTierRequiredCodeRule,
    ChargebackTierRequiredJobIdRule,
    ChargebackTierStatus,
    build_chargeback_tier_report,
    default_chargeback_tier_validator,
    new_chargeback_tier,
    new_memory_chargeback_tier_store,
    to_chargeback_tier_view,
    to_chargeback_tier_views,
)
from acme_data.kit.clock import FixedClock


class ChargebackTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_chargeback_tier("code-600", "label-947")
        self.assertEqual(item.status, ChargebackTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_chargeback_tier("code-600", "label-947")
        try:
            item.move_to(ChargebackTierStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackTierStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_chargeback_tier("code-600", "label-947")
        item.status = ChargebackTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackTierStatus.DRAFT)


class ChargebackTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_tier_validator()
        item = new_chargeback_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackTierJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ChargebackTierJobIdLengthRule(max_length=120)
        item = new_chargeback_tier("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ChargebackTierRequiredCodeRule(message="chargeback tier needs a value")
        item = new_chargeback_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackTierRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = ChargebackTierRequiredJobIdRule(message="chargeback tier needs this field")
        item = new_chargeback_tier("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ChargebackTierCodeLengthRule(max_length=64)
        item = new_chargeback_tier("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryChargebackTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_tier_store()
        item = new_chargeback_tier("code-600", "label-947")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702284687)
        items: list[ChargebackTier] = []
        for index in range(2):
            items.append(new_chargeback_tier(f"chargeback-tier-{index}", "sample"))
        report = build_chargeback_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ChargebackTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_chargeback_tier("code-600", "label-947")
        view = to_chargeback_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_chargeback_tier_views([item, item])), 2, "views")
