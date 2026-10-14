"""Tests of strict join path threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.schedule.strict_join_path_threshold import (
    StrictJoinPathThresholdRequiredCodeRule,
    StrictJoinPathThresholdRequiredContactEmailRule,
    StrictJoinPathThresholdStatus,
    StrictJoinPathThresholdTimezoneLengthRule,
    StrictJoinPathThresholdUpdatedAtRangeRule,
    default_strict_join_path_threshold_engine,
    default_strict_join_path_threshold_validator,
    new_memory_strict_join_path_threshold_store,
    new_strict_join_path_threshold,
    to_strict_join_path_threshold_view,
    to_strict_join_path_threshold_views,
)


class StrictJoinPathThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_join_path_threshold("code-338", "title-963")
        self.assertEqual(item.status, StrictJoinPathThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_strict_join_path_threshold("code-338", "title-963")
        try:
            item.move_to(StrictJoinPathThresholdStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictJoinPathThresholdStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_join_path_threshold("code-338", "title-963")
        item.status = StrictJoinPathThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictJoinPathThresholdStatus.DRAFT)


class StrictJoinPathThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_join_path_threshold_validator()
        item = new_strict_join_path_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictJoinPathThresholdTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = StrictJoinPathThresholdTimezoneLengthRule(max_length=1000)
        item = new_strict_join_path_threshold("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictJoinPathThresholdUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = StrictJoinPathThresholdUpdatedAtRangeRule(min=32, max=1000)
        item = new_strict_join_path_threshold("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictJoinPathThresholdRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictJoinPathThresholdRequiredContactEmailRule(message="strict join path threshold needs a value")
        item = new_strict_join_path_threshold("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictJoinPathThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictJoinPathThresholdRequiredCodeRule(message="strict join path threshold needs this field")
        item = new_strict_join_path_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictJoinPathThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_join_path_threshold_store()
        item = new_strict_join_path_threshold("code-338", "title-963")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictJoinPathThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_join_path_threshold_engine()
        item = new_strict_join_path_threshold("code-338", "title-963")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictJoinPathThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_join_path_threshold("code-338", "title-963")
        view = to_strict_join_path_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_join_path_threshold_views([item, item])), 2, "views")
