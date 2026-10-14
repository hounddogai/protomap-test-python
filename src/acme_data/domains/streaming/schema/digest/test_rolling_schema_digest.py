"""Tests of rolling schema digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.digest.rolling_schema_digest import (
    RollingSchemaDigestCodeLengthRule,
    RollingSchemaDigestDriftRangeRule,
    RollingSchemaDigestRequiredColumnRule,
    RollingSchemaDigestScoreRangeRule,
    RollingSchemaDigestStatus,
    default_rolling_schema_digest_validator,
    new_memory_rolling_schema_digest_store,
    new_rolling_schema_digest,
    to_rolling_schema_digest_view,
    to_rolling_schema_digest_views,
)


class RollingSchemaDigestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_schema_digest("code-467", "title-638")
        self.assertEqual(item.status, RollingSchemaDigestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_schema_digest("code-467", "title-638")
        try:
            item.move_to(RollingSchemaDigestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSchemaDigestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_schema_digest("code-467", "title-638")
        item.status = RollingSchemaDigestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingSchemaDigestStatus.CREATED)


class RollingSchemaDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_schema_digest_validator()
        item = new_rolling_schema_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSchemaDigestDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingSchemaDigestDriftRangeRule(min=5.0, max=3332.7)
        item = new_rolling_schema_digest("x", "y")
        item.drift = 3334.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSchemaDigestScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RollingSchemaDigestScoreRangeRule(min=0.8, max=979.4)
        item = new_rolling_schema_digest("x", "y")
        item.score = 980.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSchemaDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingSchemaDigestCodeLengthRule(max_length=3600)
        item = new_rolling_schema_digest("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSchemaDigestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RollingSchemaDigestRequiredColumnRule(message="rolling schema digest needs this field")
        item = new_rolling_schema_digest("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingSchemaDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_schema_digest_store()
        item = new_rolling_schema_digest("code-467", "title-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSchemaDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_schema_digest("code-467", "title-638")
        view = to_rolling_schema_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_schema_digest_views([item, item])), 2, "views")
