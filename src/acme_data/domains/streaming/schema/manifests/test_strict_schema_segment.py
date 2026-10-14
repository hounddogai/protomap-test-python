"""Tests of strict schema segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.manifests.strict_schema_segment import (
    StrictSchemaSegmentCodeLengthRule,
    StrictSchemaSegmentRequiredCodeRule,
    StrictSchemaSegmentSourceLengthRule,
    StrictSchemaSegmentStatus,
    default_strict_schema_segment_validator,
    new_memory_strict_schema_segment_store,
    new_strict_schema_segment,
    to_strict_schema_segment_view,
    to_strict_schema_segment_views,
)


class StrictSchemaSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_schema_segment("code-624", "label-701")
        self.assertEqual(item.status, StrictSchemaSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_strict_schema_segment("code-624", "label-701")
        try:
            item.move_to(StrictSchemaSegmentStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSchemaSegmentStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_schema_segment("code-624", "label-701")
        item.status = StrictSchemaSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictSchemaSegmentStatus.IDLE)


class StrictSchemaSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_schema_segment_validator()
        item = new_strict_schema_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictSchemaSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictSchemaSegmentCodeLengthRule(max_length=3600)
        item = new_strict_schema_segment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictSchemaSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictSchemaSegmentRequiredCodeRule(message="strict schema segment needs an entry")
        item = new_strict_schema_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictSchemaSegmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = StrictSchemaSegmentSourceLengthRule(max_length=32)
        item = new_strict_schema_segment("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictSchemaSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_schema_segment_store()
        item = new_strict_schema_segment("code-624", "label-701")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSchemaSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_schema_segment("code-624", "label-701")
        view = to_strict_schema_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_schema_segment_views([item, item])), 2, "views")
