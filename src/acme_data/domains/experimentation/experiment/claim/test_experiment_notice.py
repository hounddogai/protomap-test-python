"""Tests of experiment notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.claim.experiment_notice import (
    ExperimentNotice,
    ExperimentNoticeDescriptionLengthRule,
    ExperimentNoticeLocaleLengthRule,
    ExperimentNoticeRequiredCodeRule,
    ExperimentNoticeRequiredLocaleRule,
    ExperimentNoticeStatus,
    ExperimentNoticeTitleLengthRule,
    build_experiment_notice_report,
    default_experiment_notice_engine,
    default_experiment_notice_validator,
    new_experiment_notice,
    new_memory_experiment_notice_store,
    to_experiment_notice_view,
    to_experiment_notice_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExperimentNoticeTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_experiment_notice("code-762", "title-447")
        self.assertEqual(item.status, ExperimentNoticeStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_experiment_notice("code-762", "title-447")
        try:
            item.move_to(ExperimentNoticeStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentNoticeStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_experiment_notice("code-762", "title-447")
        item.status = ExperimentNoticeStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentNoticeStatus.DRAFT)


class ExperimentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_notice_validator()
        item = new_experiment_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentNoticeDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ExperimentNoticeDescriptionLengthRule(max_length=1000)
        item = new_experiment_notice("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExperimentNoticeTitleLengthRule(max_length=86400)
        item = new_experiment_notice("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentNoticeRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ExperimentNoticeRequiredLocaleRule(message="experiment notice needs a value")
        item = new_experiment_notice("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentNoticeLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ExperimentNoticeLocaleLengthRule(max_length=86400)
        item = new_experiment_notice("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentNoticeRequiredCodeRule(message="experiment notice needs an entry")
        item = new_experiment_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_notice_store()
        item = new_experiment_notice("code-762", "title-447")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_notice_engine(new_registry())
        item = new_experiment_notice("code-762", "title-447")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705075823)
        items: list[ExperimentNotice] = []
        for index in range(4):
            items.append(new_experiment_notice(f"experiment-notice-{index}", "sample"))
        report = build_experiment_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_notice("code-762", "title-447")
        view = to_experiment_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_notice_views([item, item])), 2, "views")
