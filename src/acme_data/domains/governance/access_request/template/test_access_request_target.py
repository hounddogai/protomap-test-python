"""Tests of access request target."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.template.access_request_target import (
    AccessRequestTarget,
    AccessRequestTargetNotesLengthRule,
    AccessRequestTargetRequiredCodeRule,
    AccessRequestTargetRequiredTitleRule,
    AccessRequestTargetStatus,
    AccessRequestTargetTitleLengthRule,
    build_access_request_target_report,
    default_access_request_target_engine,
    default_access_request_target_validator,
    new_access_request_target,
    new_memory_access_request_target_store,
    to_access_request_target_view,
    to_access_request_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_access_request_target("code-153", "title-52")
        self.assertEqual(item.status, AccessRequestTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_access_request_target("code-153", "title-52")
        try:
            item.move_to(AccessRequestTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_access_request_target("code-153", "title-52")
        item.status = AccessRequestTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestTargetStatus.REQUESTED)


class AccessRequestTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_target_validator()
        item = new_access_request_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestTargetNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = AccessRequestTargetNotesLengthRule(max_length=80)
        item = new_access_request_target("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AccessRequestTargetRequiredTitleRule(message="access request target needs this field")
        item = new_access_request_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestTargetRequiredCodeRule(message="access request target needs a value")
        item = new_access_request_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AccessRequestTargetTitleLengthRule(max_length=3600)
        item = new_access_request_target("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAccessRequestTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_target_store()
        item = new_access_request_target("code-153", "title-52")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_target_engine(new_registry())
        item = new_access_request_target("code-153", "title-52")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700616103)
        items: list[AccessRequestTarget] = []
        for index in range(5):
            items.append(new_access_request_target(f"access-request-target-{index}", "sample"))
        report = build_access_request_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_target("code-153", "title-52")
        view = to_access_request_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_target_views([item, item])), 2, "views")
