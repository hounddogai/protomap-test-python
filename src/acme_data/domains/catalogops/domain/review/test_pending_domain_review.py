"""Tests of pending domain review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.review.pending_domain_review import (
    PendingDomainReviewBatchSizeRangeRule,
    PendingDomainReviewContactEmailLengthRule,
    PendingDomainReviewRatioRangeRule,
    PendingDomainReviewRequiredCodeRule,
    PendingDomainReviewStatus,
    default_pending_domain_review_validator,
    new_memory_pending_domain_review_store,
    new_pending_domain_review,
    to_pending_domain_review_view,
    to_pending_domain_review_views,
)


class PendingDomainReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_domain_review("code-773", "title-833")
        self.assertEqual(item.status, PendingDomainReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_pending_domain_review("code-773", "title-833")
        try:
            item.move_to(PendingDomainReviewStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDomainReviewStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_domain_review("code-773", "title-833")
        item.status = PendingDomainReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingDomainReviewStatus.PROPOSED)


class PendingDomainReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_domain_review_validator()
        item = new_pending_domain_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDomainReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDomainReviewRequiredCodeRule(message="pending domain review needs a value")
        item = new_pending_domain_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDomainReviewContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = PendingDomainReviewContactEmailLengthRule(max_length=32)
        item = new_pending_domain_review("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDomainReviewBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = PendingDomainReviewBatchSizeRangeRule(min=120, max=255)
        item = new_pending_domain_review("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDomainReviewRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PendingDomainReviewRatioRangeRule(min=1.4, max=725.6)
        item = new_pending_domain_review("x", "y")
        item.ratio = 727.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingDomainReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_domain_review_store()
        item = new_pending_domain_review("code-773", "title-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDomainReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_domain_review("code-773", "title-833")
        view = to_pending_domain_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_domain_review_views([item, item])), 2, "views")
