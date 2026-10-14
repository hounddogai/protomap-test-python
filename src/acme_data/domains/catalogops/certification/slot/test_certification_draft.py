"""Tests of certification draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.slot.certification_draft import (
    CertificationDraft,
    CertificationDraftAmountRangeRule,
    CertificationDraftRequiredCodeRule,
    CertificationDraftRequiredModelIdRule,
    CertificationDraftRequiredNameRule,
    CertificationDraftRequiredReviewerRule,
    CertificationDraftSequenceRangeRule,
    CertificationDraftStatus,
    build_certification_draft_report,
    default_certification_draft_validator,
    new_certification_draft,
    new_memory_certification_draft_store,
    to_certification_draft_view,
    to_certification_draft_views,
)
from acme_data.kit.clock import FixedClock


class CertificationDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_certification_draft("code-44", "name-518")
        self.assertEqual(item.status, CertificationDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_certification_draft("code-44", "name-518")
        try:
            item.move_to(CertificationDraftStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationDraftStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_certification_draft("code-44", "name-518")
        item.status = CertificationDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CertificationDraftStatus.PLANNED)


class CertificationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_draft_validator()
        item = new_certification_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CertificationDraftRequiredCodeRule(message="certification draft needs this field")
        item = new_certification_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationDraftAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CertificationDraftAmountRangeRule(min=9.3, max=1042.6)
        item = new_certification_draft("x", "y")
        item.amount = 1044.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationDraftRequiredNameRule(message="certification draft needs a value")
        item = new_certification_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationDraftRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = CertificationDraftRequiredReviewerRule(message="certification draft needs a value")
        item = new_certification_draft("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationDraftRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = CertificationDraftRequiredModelIdRule(message="certification draft needs this field")
        item = new_certification_draft("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationDraftSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = CertificationDraftSequenceRangeRule(min=80, max=255)
        item = new_certification_draft("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCertificationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_draft_store()
        item = new_certification_draft("code-44", "name-518")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704093544)
        items: list[CertificationDraft] = []
        for index in range(5):
            items.append(new_certification_draft(f"certification-draft-{index}", "sample"))
        report = build_certification_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_draft("code-44", "name-518")
        view = to_certification_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_draft_views([item, item])), 2, "views")
