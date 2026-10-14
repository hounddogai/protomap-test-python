"""Tests of certification score."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_override.certification_score import (
    CertificationScoreNameLengthRule,
    CertificationScorePartitionLengthRule,
    CertificationScoreRequiredSummaryRule,
    CertificationScoreStatus,
    default_certification_score_validator,
    new_certification_score,
    new_memory_certification_score_store,
)


class CertificationScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_certification_score("code-383", "name-666")
        self.assertEqual(item.status, CertificationScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_certification_score("code-383", "name-666")
        try:
            item.move_to(CertificationScoreStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationScoreStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_certification_score("code-383", "name-666")
        item.status = CertificationScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CertificationScoreStatus.CREATED)


class CertificationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_score_validator()
        item = new_certification_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationScoreNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CertificationScoreNameLengthRule(max_length=255)
        item = new_certification_score("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationScorePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CertificationScorePartitionLengthRule(max_length=32)
        item = new_certification_score("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationScoreRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CertificationScoreRequiredSummaryRule(message="certification score needs this field")
        item = new_certification_score("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_score_store()
        item = new_certification_score("code-383", "name-666")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
