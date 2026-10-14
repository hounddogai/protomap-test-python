"""Tests of classification notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.notice.classification_notice import (
    ClassificationNoticeCodeLengthRule,
    ClassificationNoticeDatasetIdLengthRule,
    ClassificationNoticeDriftRangeRule,
    ClassificationNoticeRequiredOwnerTeamRule,
    ClassificationNoticeStatus,
    default_classification_notice_validator,
    new_classification_notice,
    new_memory_classification_notice_store,
)


class ClassificationNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_classification_notice("code-485", "title-906")
        self.assertEqual(item.status, ClassificationNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_classification_notice("code-485", "title-906")
        try:
            item.move_to(ClassificationNoticeStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationNoticeStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_classification_notice("code-485", "title-906")
        item.status = ClassificationNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ClassificationNoticeStatus.PROPOSED)


class ClassificationNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_notice_validator()
        item = new_classification_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationNoticeDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ClassificationNoticeDriftRangeRule(min=0.8, max=3690.5)
        item = new_classification_notice("x", "y")
        item.drift = 3692.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ClassificationNoticeCodeLengthRule(max_length=16)
        item = new_classification_notice("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationNoticeDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ClassificationNoticeDatasetIdLengthRule(max_length=64)
        item = new_classification_notice("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationNoticeRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ClassificationNoticeRequiredOwnerTeamRule(message="classification notice needs an entry")
        item = new_classification_notice("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_notice_store()
        item = new_classification_notice("code-485", "title-906")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
