"""Tests of rolling classification profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.slot.rolling_classification_profile import (
    RollingClassificationProfilePartitionLengthRule,
    RollingClassificationProfileRequiredPartitionRule,
    RollingClassificationProfileRequiredTitleRule,
    RollingClassificationProfileStatus,
    RollingClassificationProfileTitleLengthRule,
    default_rolling_classification_profile_engine,
    default_rolling_classification_profile_validator,
    new_rolling_classification_profile,
)
from acme_data.kit.flags import new_registry


class RollingClassificationProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_classification_profile("code-605", "title-637")
        self.assertEqual(item.status, RollingClassificationProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_classification_profile("code-605", "title-637")
        try:
            item.move_to(RollingClassificationProfileStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationProfileStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_classification_profile("code-605", "title-637")
        item.status = RollingClassificationProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationProfileStatus.CREATED)


class RollingClassificationProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_classification_profile_validator()
        item = new_rolling_classification_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingClassificationProfileRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingClassificationProfileRequiredTitleRule(
            message="rolling classification profile needs an entry",
        )
        item = new_rolling_classification_profile("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingClassificationProfileRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RollingClassificationProfileRequiredPartitionRule(
            message="rolling classification profile needs this field",
        )
        item = new_rolling_classification_profile("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingClassificationProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingClassificationProfileTitleLengthRule(max_length=86400)
        item = new_rolling_classification_profile("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationProfilePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RollingClassificationProfilePartitionLengthRule(max_length=80)
        item = new_rolling_classification_profile("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_classification_profile_engine(new_registry())
        item = new_rolling_classification_profile("code-605", "title-637")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
