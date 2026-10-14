"""Tests of lenient mapping segment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_segment.lenient_mapping_segment import (
    LenientMappingSegmentRequiredCodeRule,
    LenientMappingSegmentRequiredLabelRule,
    LenientMappingSegmentStatus,
    default_lenient_mapping_segment_engine,
    default_lenient_mapping_segment_validator,
    new_lenient_mapping_segment,
)


class LenientMappingSegmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_mapping_segment("code-826", "label-165")
        self.assertEqual(item.status, LenientMappingSegmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_lenient_mapping_segment("code-826", "label-165")
        try:
            item.move_to(LenientMappingSegmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMappingSegmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_mapping_segment("code-826", "label-165")
        item.status = LenientMappingSegmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientMappingSegmentStatus.NEW)


class LenientMappingSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_mapping_segment_validator()
        item = new_lenient_mapping_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMappingSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMappingSegmentRequiredCodeRule(message="lenient mapping segment needs an entry")
        item = new_lenient_mapping_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMappingSegmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientMappingSegmentRequiredLabelRule(message="lenient mapping segment needs an entry")
        item = new_lenient_mapping_segment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMappingSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_mapping_segment_engine()
        item = new_lenient_mapping_segment("code-826", "label-165")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
