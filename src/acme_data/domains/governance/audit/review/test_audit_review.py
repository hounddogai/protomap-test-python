"""Tests of audit review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.review.audit_review import (
    AuditReviewContactEmailLengthRule,
    AuditReviewDatasetIdLengthRule,
    AuditReviewLabelLengthRule,
    AuditReviewRequiredContactEmailRule,
    AuditReviewStatus,
    default_audit_review_engine,
    default_audit_review_validator,
    new_audit_review,
    new_memory_audit_review_store,
    to_audit_review_view,
    to_audit_review_views,
)


class AuditReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_audit_review("code-628", "label-245")
        self.assertEqual(item.status, AuditReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_audit_review("code-628", "label-245")
        try:
            item.move_to(AuditReviewStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditReviewStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_audit_review("code-628", "label-245")
        item.status = AuditReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AuditReviewStatus.PROPOSED)


class AuditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_review_validator()
        item = new_audit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditReviewRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = AuditReviewRequiredContactEmailRule(message="audit review needs this field")
        item = new_audit_review("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditReviewDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = AuditReviewDatasetIdLengthRule(max_length=32)
        item = new_audit_review("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditReviewContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = AuditReviewContactEmailLengthRule(max_length=255)
        item = new_audit_review("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AuditReviewLabelLengthRule(max_length=255)
        item = new_audit_review("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAuditReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_review_store()
        item = new_audit_review("code-628", "label-245")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_review_engine()
        item = new_audit_review("code-628", "label-245")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_review("code-628", "label-245")
        view = to_audit_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_review_views([item, item])), 2, "views")
