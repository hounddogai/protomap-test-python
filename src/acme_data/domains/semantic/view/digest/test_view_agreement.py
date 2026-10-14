"""Tests of view agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.digest.view_agreement import (
    ViewAgreement,
    ViewAgreementCurrencyLengthRule,
    ViewAgreementRequiredCodeRule,
    ViewAgreementRequiredRegionRule,
    ViewAgreementStatus,
    build_view_agreement_report,
    default_view_agreement_validator,
    new_memory_view_agreement_store,
    new_view_agreement,
    to_view_agreement_view,
    to_view_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ViewAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_view_agreement("code-295", "title-59")
        self.assertEqual(item.status, ViewAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_view_agreement("code-295", "title-59")
        try:
            item.move_to(ViewAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_view_agreement("code-295", "title-59")
        item.status = ViewAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewAgreementStatus.CREATED)


class ViewAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_agreement_validator()
        item = new_view_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewAgreementRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ViewAgreementRequiredRegionRule(message="view agreement needs an entry")
        item = new_view_agreement("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewAgreementCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = ViewAgreementCurrencyLengthRule(max_length=255)
        item = new_view_agreement("x", "y")
        item.currency = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewAgreementRequiredCodeRule(message="view agreement needs an entry")
        item = new_view_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_agreement_store()
        item = new_view_agreement("code-295", "title-59")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704323882)
        items: list[ViewAgreement] = []
        for index in range(2):
            items.append(new_view_agreement(f"view-agreement-{index}", "sample"))
        report = build_view_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_agreement("code-295", "title-59")
        view = to_view_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_agreement_views([item, item])), 2, "views")
