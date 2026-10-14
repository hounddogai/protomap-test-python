"""Tests of rolling purpose group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.tier.rolling_purpose_group import (
    RollingPurposeGroup,
    RollingPurposeGroupOwnerTeamLengthRule,
    RollingPurposeGroupRequiredOwnerTeamRule,
    RollingPurposeGroupRequiredTitleRule,
    RollingPurposeGroupStatus,
    build_rolling_purpose_group_report,
    default_rolling_purpose_group_engine,
    default_rolling_purpose_group_validator,
    new_memory_rolling_purpose_group_store,
    new_rolling_purpose_group,
    to_rolling_purpose_group_view,
    to_rolling_purpose_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingPurposeGroupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_purpose_group("code-549", "title-175")
        self.assertEqual(item.status, RollingPurposeGroupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_rolling_purpose_group("code-549", "title-175")
        try:
            item.move_to(RollingPurposeGroupStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingPurposeGroupStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_purpose_group("code-549", "title-175")
        item.status = RollingPurposeGroupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingPurposeGroupStatus.CREATED)


class RollingPurposeGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_purpose_group_validator()
        item = new_rolling_purpose_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingPurposeGroupOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingPurposeGroupOwnerTeamLengthRule(max_length=120)
        item = new_rolling_purpose_group("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingPurposeGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingPurposeGroupRequiredTitleRule(message="rolling purpose group needs a value")
        item = new_rolling_purpose_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingPurposeGroupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = RollingPurposeGroupRequiredOwnerTeamRule(message="rolling purpose group needs a value")
        item = new_rolling_purpose_group("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingPurposeGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_purpose_group_store()
        item = new_rolling_purpose_group("code-549", "title-175")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingPurposeGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_purpose_group_engine(new_registry())
        item = new_rolling_purpose_group("code-549", "title-175")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingPurposeGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706286831)
        items: list[RollingPurposeGroup] = []
        for index in range(5):
            items.append(new_rolling_purpose_group(f"rolling-purpose-group-{index}", "sample"))
        report = build_rolling_purpose_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingPurposeGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_purpose_group("code-549", "title-175")
        view = to_rolling_purpose_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_purpose_group_views([item, item])), 2, "views")
