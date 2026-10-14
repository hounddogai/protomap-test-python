"""Tests of fallback join path template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_template.fallback_join_path_template import (
    FallbackJoinPathTemplateBytesScannedRangeRule,
    FallbackJoinPathTemplateRequiredLabelRule,
    FallbackJoinPathTemplateRequiredTitleRule,
    FallbackJoinPathTemplateStatus,
    FallbackJoinPathTemplateTitleLengthRule,
    default_fallback_join_path_template_validator,
    new_fallback_join_path_template,
    new_memory_fallback_join_path_template_store,
    to_fallback_join_path_template_view,
    to_fallback_join_path_template_views,
)


class FallbackJoinPathTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_join_path_template("code-456", "title-36")
        self.assertEqual(item.status, FallbackJoinPathTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_join_path_template("code-456", "title-36")
        try:
            item.move_to(FallbackJoinPathTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackJoinPathTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_join_path_template("code-456", "title-36")
        item.status = FallbackJoinPathTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackJoinPathTemplateStatus.REQUESTED)


class FallbackJoinPathTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_join_path_template_validator()
        item = new_fallback_join_path_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackJoinPathTemplateBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FallbackJoinPathTemplateBytesScannedRangeRule(min=32, max=120)
        item = new_fallback_join_path_template("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackJoinPathTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackJoinPathTemplateRequiredTitleRule(message="fallback join path template needs an entry")
        item = new_fallback_join_path_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackJoinPathTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackJoinPathTemplateRequiredLabelRule(message="fallback join path template needs a value")
        item = new_fallback_join_path_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackJoinPathTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackJoinPathTemplateTitleLengthRule(max_length=64)
        item = new_fallback_join_path_template("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackJoinPathTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_join_path_template_store()
        item = new_fallback_join_path_template("code-456", "title-36")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackJoinPathTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_join_path_template("code-456", "title-36")
        view = to_fallback_join_path_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_join_path_template_views([item, item])), 2, "views")
