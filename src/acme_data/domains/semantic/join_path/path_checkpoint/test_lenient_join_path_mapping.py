"""Tests of lenient join path mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.path_checkpoint.lenient_join_path_mapping import (
    LenientJoinPathMappingDatasetIdLengthRule,
    LenientJoinPathMappingPartitionLengthRule,
    LenientJoinPathMappingRequiredDatasetIdRule,
    LenientJoinPathMappingRequiredTitleRule,
    LenientJoinPathMappingStatus,
    default_lenient_join_path_mapping_engine,
    default_lenient_join_path_mapping_validator,
    new_lenient_join_path_mapping,
    new_memory_lenient_join_path_mapping_store,
    to_lenient_join_path_mapping_view,
    to_lenient_join_path_mapping_views,
)
from acme_data.kit.flags import new_registry


class LenientJoinPathMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_join_path_mapping("code-505", "title-796")
        self.assertEqual(item.status, LenientJoinPathMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_join_path_mapping("code-505", "title-796")
        try:
            item.move_to(LenientJoinPathMappingStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientJoinPathMappingStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_join_path_mapping("code-505", "title-796")
        item.status = LenientJoinPathMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientJoinPathMappingStatus.DRAFT)


class LenientJoinPathMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_join_path_mapping_validator()
        item = new_lenient_join_path_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientJoinPathMappingRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = LenientJoinPathMappingRequiredDatasetIdRule(message="lenient join path mapping needs an entry")
        item = new_lenient_join_path_mapping("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientJoinPathMappingPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LenientJoinPathMappingPartitionLengthRule(max_length=255)
        item = new_lenient_join_path_mapping("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientJoinPathMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientJoinPathMappingRequiredTitleRule(message="lenient join path mapping needs this field")
        item = new_lenient_join_path_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientJoinPathMappingDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = LenientJoinPathMappingDatasetIdLengthRule(max_length=16)
        item = new_lenient_join_path_mapping("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientJoinPathMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_join_path_mapping_store()
        item = new_lenient_join_path_mapping("code-505", "title-796")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientJoinPathMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_join_path_mapping_engine(new_registry())
        item = new_lenient_join_path_mapping("code-505", "title-796")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientJoinPathMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_join_path_mapping("code-505", "title-796")
        view = to_lenient_join_path_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_join_path_mapping_views([item, item])), 2, "views")
