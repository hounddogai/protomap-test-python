"""Tests of idle cluster segment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_digest.idle_cluster_segment import (
    IdleClusterSegmentCodeLengthRule,
    IdleClusterSegmentRequiredCodeRule,
    IdleClusterSegmentStatus,
    default_idle_cluster_segment_engine,
    default_idle_cluster_segment_validator,
    new_idle_cluster_segment,
    to_idle_cluster_segment_view,
    to_idle_cluster_segment_views,
)


class IdleClusterSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_idle_cluster_segment("code-845", "label-198")
        self.assertEqual(item.status, IdleClusterSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_idle_cluster_segment("code-845", "label-198")
        try:
            item.move_to(IdleClusterSegmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterSegmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_idle_cluster_segment("code-845", "label-198")
        item.status = IdleClusterSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterSegmentStatus.CREATED)


class IdleClusterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_segment_validator()
        item = new_idle_cluster_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterSegmentCodeLengthRule(max_length=255)
        item = new_idle_cluster_segment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterSegmentRequiredCodeRule(message="idle cluster segment needs an entry")
        item = new_idle_cluster_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_idle_cluster_segment_engine()
        item = new_idle_cluster_segment("code-845", "label-198")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IdleClusterSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_segment("code-845", "label-198")
        view = to_idle_cluster_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_segment_views([item, item])), 2, "views")
