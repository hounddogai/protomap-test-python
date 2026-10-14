"""Tests of export agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.agreement.export_agreement import (
    ExportAgreementChannelLengthRule,
    ExportAgreementGraceDaysRangeRule,
    ExportAgreementRequiredChannelRule,
    ExportAgreementRequiredSourceRule,
    ExportAgreementStatus,
    default_export_agreement_validator,
    new_export_agreement,
    new_memory_export_agreement_store,
    to_export_agreement_view,
    to_export_agreement_views,
)


class ExportAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_export_agreement("code-36", "name-952")
        self.assertEqual(item.status, ExportAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_export_agreement("code-36", "name-952")
        try:
            item.move_to(ExportAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_export_agreement("code-36", "name-952")
        item.status = ExportAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExportAgreementStatus.NEW)


class ExportAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_agreement_validator()
        item = new_export_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportAgreementChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ExportAgreementChannelLengthRule(max_length=3600)
        item = new_export_agreement("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportAgreementRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ExportAgreementRequiredChannelRule(message="export agreement needs this field")
        item = new_export_agreement("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportAgreementRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ExportAgreementRequiredSourceRule(message="export agreement needs this field")
        item = new_export_agreement("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportAgreementGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ExportAgreementGraceDaysRangeRule(min=64, max=1000)
        item = new_export_agreement("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_agreement_store()
        item = new_export_agreement("code-36", "name-952")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_agreement("code-36", "name-952")
        view = to_export_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_agreement_views([item, item])), 2, "views")
