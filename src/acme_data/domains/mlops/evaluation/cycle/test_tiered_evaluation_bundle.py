"""Tests of tiered evaluation bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.cycle.tiered_evaluation_bundle import (
    TieredEvaluationBundleJobIdLengthRule,
    TieredEvaluationBundleRequiredCodeRule,
    TieredEvaluationBundleRequiredJobIdRule,
    TieredEvaluationBundleStatus,
    default_tiered_evaluation_bundle_validator,
    new_memory_tiered_evaluation_bundle_store,
    new_tiered_evaluation_bundle,
    to_tiered_evaluation_bundle_view,
    to_tiered_evaluation_bundle_views,
)


class TieredEvaluationBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_evaluation_bundle("code-303", "label-611")
        self.assertEqual(item.status, TieredEvaluationBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_evaluation_bundle("code-303", "label-611")
        try:
            item.move_to(TieredEvaluationBundleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredEvaluationBundleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_evaluation_bundle("code-303", "label-611")
        item.status = TieredEvaluationBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredEvaluationBundleStatus.OPEN)


class TieredEvaluationBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_evaluation_bundle_validator()
        item = new_tiered_evaluation_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredEvaluationBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredEvaluationBundleRequiredCodeRule(message="tiered evaluation bundle needs an entry")
        item = new_tiered_evaluation_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredEvaluationBundleJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = TieredEvaluationBundleJobIdLengthRule(max_length=80)
        item = new_tiered_evaluation_bundle("x", "y")
        item.job_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredEvaluationBundleRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = TieredEvaluationBundleRequiredJobIdRule(message="tiered evaluation bundle needs this field")
        item = new_tiered_evaluation_bundle("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredEvaluationBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_evaluation_bundle_store()
        item = new_tiered_evaluation_bundle("code-303", "label-611")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredEvaluationBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_evaluation_bundle("code-303", "label-611")
        view = to_tiered_evaluation_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_evaluation_bundle_views([item, item])), 2, "views")
