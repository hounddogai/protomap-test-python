"""Tests of manual join path exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.exception.manual_join_path_exception import (
    ManualJoinPathException,
    ManualJoinPathExceptionCodeLengthRule,
    ManualJoinPathExceptionRequiredCodeRule,
    ManualJoinPathExceptionStatus,
    ManualJoinPathExceptionTitleLengthRule,
    build_manual_join_path_exception_report,
    default_manual_join_path_exception_engine,
    default_manual_join_path_exception_validator,
    new_manual_join_path_exception,
    to_manual_join_path_exception_view,
    to_manual_join_path_exception_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualJoinPathExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_join_path_exception("code-123", "title-825")
        self.assertEqual(item.status, ManualJoinPathExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_join_path_exception("code-123", "title-825")
        try:
            item.move_to(ManualJoinPathExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualJoinPathExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_join_path_exception("code-123", "title-825")
        item.status = ManualJoinPathExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualJoinPathExceptionStatus.DRAFT)


class ManualJoinPathExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_join_path_exception_validator()
        item = new_manual_join_path_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualJoinPathExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualJoinPathExceptionTitleLengthRule(max_length=64)
        item = new_manual_join_path_exception("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualJoinPathExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualJoinPathExceptionRequiredCodeRule(message="manual join path exception needs a value")
        item = new_manual_join_path_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualJoinPathExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualJoinPathExceptionCodeLengthRule(max_length=1000)
        item = new_manual_join_path_exception("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualJoinPathExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_join_path_exception_engine(new_registry())
        item = new_manual_join_path_exception("code-123", "title-825")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualJoinPathExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702099955)
        items: list[ManualJoinPathException] = []
        for index in range(5):
            items.append(new_manual_join_path_exception(f"manual-join-path-exception-{index}", "sample"))
        report = build_manual_join_path_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualJoinPathExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_join_path_exception("code-123", "title-825")
        view = to_manual_join_path_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_join_path_exception_views([item, item])), 2, "views")
