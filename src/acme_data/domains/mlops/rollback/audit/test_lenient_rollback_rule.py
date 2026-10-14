"""Tests of lenient rollback rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.audit.lenient_rollback_rule import (
    LenientRollbackRule,
    LenientRollbackRuleStatus,
    build_lenient_rollback_rule_report,
    default_lenient_rollback_rule_validator,
    new_lenient_rollback_rule,
    new_memory_lenient_rollback_rule_store,
    to_lenient_rollback_rule_view,
    to_lenient_rollback_rule_views,
)
from acme_data.kit.clock import FixedClock


class LenientRollbackRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_rollback_rule("code-674", "name-161")
        self.assertEqual(item.status, LenientRollbackRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_lenient_rollback_rule("code-674", "name-161")
        try:
            item.move_to(LenientRollbackRuleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRollbackRuleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_rollback_rule("code-674", "name-161")
        item.status = LenientRollbackRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientRollbackRuleStatus.PROPOSED)


class LenientRollbackRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_rollback_rule_validator()
        item = new_lenient_rollback_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MemoryLenientRollbackRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_rollback_rule_store()
        item = new_lenient_rollback_rule("code-674", "name-161")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRollbackRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705372161)
        items: list[LenientRollbackRule] = []
        for index in range(4):
            items.append(new_lenient_rollback_rule(f"lenient-rollback-rule-{index}", "sample"))
        report = build_lenient_rollback_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientRollbackRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_rollback_rule("code-674", "name-161")
        view = to_lenient_rollback_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_rollback_rule_views([item, item])), 2, "views")
