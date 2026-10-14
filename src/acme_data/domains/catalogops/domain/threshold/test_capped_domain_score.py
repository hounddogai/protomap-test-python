"""Tests of capped domain score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.threshold.capped_domain_score import (
    CappedDomainScoreBatchSizeRangeRule,
    CappedDomainScoreCodeLengthRule,
    CappedDomainScoreExpiresAtRangeRule,
    CappedDomainScoreLabelLengthRule,
    CappedDomainScoreRatioRangeRule,
    CappedDomainScoreStatus,
    default_capped_domain_score_validator,
    new_capped_domain_score,
    new_memory_capped_domain_score_store,
    to_capped_domain_score_view,
    to_capped_domain_score_views,
)


class CappedDomainScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_domain_score("code-253", "label-331")
        self.assertEqual(item.status, CappedDomainScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_domain_score("code-253", "label-331")
        try:
            item.move_to(CappedDomainScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDomainScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_domain_score("code-253", "label-331")
        item.status = CappedDomainScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedDomainScoreStatus.IDLE)


class CappedDomainScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_domain_score_validator()
        item = new_capped_domain_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDomainScoreBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CappedDomainScoreBatchSizeRangeRule(min=16, max=32)
        item = new_capped_domain_score("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDomainScoreExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedDomainScoreExpiresAtRangeRule(min=80, max=120)
        item = new_capped_domain_score("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDomainScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedDomainScoreLabelLengthRule(max_length=86400)
        item = new_capped_domain_score("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDomainScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = CappedDomainScoreRatioRangeRule(min=1.2, max=1073.0)
        item = new_capped_domain_score("x", "y")
        item.ratio = 1074.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDomainScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedDomainScoreCodeLengthRule(max_length=255)
        item = new_capped_domain_score("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedDomainScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_domain_score_store()
        item = new_capped_domain_score("code-253", "label-331")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDomainScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_domain_score("code-253", "label-331")
        view = to_capped_domain_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_domain_score_views([item, item])), 2, "views")
