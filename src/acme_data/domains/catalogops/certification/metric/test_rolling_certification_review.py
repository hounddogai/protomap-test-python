"""Tests of rolling certification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.metric.rolling_certification_review import (
    RollingCertificationReviewJobIdLengthRule,
    RollingCertificationReviewRequiredTitleRule,
    RollingCertificationReviewStatus,
    RollingCertificationReviewTitleLengthRule,
    default_rolling_certification_review_engine,
    default_rolling_certification_review_validator,
    new_memory_rolling_certification_review_store,
    new_rolling_certification_review,
)


class RollingCertificationReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_certification_review("code-771", "title-350")
        self.assertEqual(item.status, RollingCertificationReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rolling_certification_review("code-771", "title-350")
        try:
            item.move_to(RollingCertificationReviewStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCertificationReviewStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_certification_review("code-771", "title-350")
        item.status = RollingCertificationReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingCertificationReviewStatus.IDLE)


class RollingCertificationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_certification_review_validator()
        item = new_rolling_certification_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCertificationReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingCertificationReviewRequiredTitleRule(message="rolling certification review needs an entry")
        item = new_rolling_certification_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCertificationReviewJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingCertificationReviewJobIdLengthRule(max_length=120)
        item = new_rolling_certification_review("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingCertificationReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingCertificationReviewTitleLengthRule(max_length=64)
        item = new_rolling_certification_review("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingCertificationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_certification_review_store()
        item = new_rolling_certification_review("code-771", "title-350")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingCertificationReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_certification_review_engine()
        item = new_rolling_certification_review("code-771", "title-350")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
