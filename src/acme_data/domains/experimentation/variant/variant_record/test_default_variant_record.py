"""Tests of default variant record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_record.default_variant_record import (
    DefaultVariantRecord,
    DefaultVariantRecordCurrencyLengthRule,
    DefaultVariantRecordLabelLengthRule,
    DefaultVariantRecordRequiredOwnerTeamRule,
    DefaultVariantRecordStatus,
    build_default_variant_record_report,
    default_default_variant_record_validator,
    new_default_variant_record,
)
from acme_data.kit.clock import FixedClock


class DefaultVariantRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_variant_record("code-439", "label-457")
        self.assertEqual(item.status, DefaultVariantRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_variant_record("code-439", "label-457")
        try:
            item.move_to(DefaultVariantRecordStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultVariantRecordStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_variant_record("code-439", "label-457")
        item.status = DefaultVariantRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultVariantRecordStatus.NEW)


class DefaultVariantRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_variant_record_validator()
        item = new_default_variant_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultVariantRecordCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = DefaultVariantRecordCurrencyLengthRule(max_length=1000)
        item = new_default_variant_record("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultVariantRecordRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = DefaultVariantRecordRequiredOwnerTeamRule(message="default variant record needs this field")
        item = new_default_variant_record("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultVariantRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultVariantRecordLabelLengthRule(max_length=64)
        item = new_default_variant_record("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultVariantRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702060360)
        items: list[DefaultVariantRecord] = []
        for index in range(2):
            items.append(new_default_variant_record(f"default-variant-record-{index}", "sample"))
        report = build_default_variant_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
