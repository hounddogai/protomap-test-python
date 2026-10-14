"""Manual rule set profiles: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualRuleSetProfileStatus(StrEnum):
    """Where a manual rule set profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualRuleSetProfile:
    """The record of a manual rule set profile and its current status."""

    code: str
    label: str
    window_days: int
    region: str
    accuracy: float
    status: ManualRuleSetProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRuleSetProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualRuleSetProfileStatus) -> bool:
        match self.status:
            case ManualRuleSetProfileStatus.NEW:
                return next_ == ManualRuleSetProfileStatus.QUEUED or next_ == ManualRuleSetProfileStatus.FAILED
            case ManualRuleSetProfileStatus.QUEUED:
                return next_ == ManualRuleSetProfileStatus.RUNNING or next_ == ManualRuleSetProfileStatus.FAILED
            case ManualRuleSetProfileStatus.RUNNING:
                match next_:
                    case ManualRuleSetProfileStatus.DONE | ManualRuleSetProfileStatus.FAILED:
                        return True
                return False
            case ManualRuleSetProfileStatus.DONE:
                match next_:
                    case ManualRuleSetProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRuleSetProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rule set profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(float(self.window_days) - self.accuracy, 2)

    def copy(self) -> ManualRuleSetProfile:
        return ManualRuleSetProfile(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            region=self.region,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_rule_set_profile(code: str, label: str) -> ManualRuleSetProfile:
    """Starts a manual rule set profile in status new."""
    return ManualRuleSetProfile(
        code=code,
        label=label,
        window_days=0,
        region="",
        accuracy=0.0,
        status=ManualRuleSetProfileStatus.NEW,
    )


class ManualRuleSetProfileRule(Protocol):
    """A rule a manual rule set profile must pass. Check returns its problems, or none."""

    def check(self, item: ManualRuleSetProfile) -> list[str]: ...


@dataclass
class ManualRuleSetProfileRequiredCodeRule:
    message: str

    def check(self, item: ManualRuleSetProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRuleSetProfileCodeLengthRule:
    max_length: int

    def check(self, item: ManualRuleSetProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRuleSetProfileRegionLengthRule:
    max_length: int

    def check(self, item: ManualRuleSetProfile) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRuleSetProfileRequiredLabelRule:
    message: str

    def check(self, item: ManualRuleSetProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRuleSetProfileValidator:
    """Runs every rule of a manual rule set profile."""

    rules: list[ManualRuleSetProfileRule]

    def validate(self, item: ManualRuleSetProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualRuleSetProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRuleSetProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rule_set_profile_validator() -> ManualRuleSetProfileValidator:
    return ManualRuleSetProfileValidator(
        rules=[ManualRuleSetProfileRequiredCodeRule(message="manual rule set profile needs this field"), ManualRuleSetProfileCodeLengthRule(max_length=3600), ManualRuleSetProfileRegionLengthRule(max_length=255), ManualRuleSetProfileRequiredLabelRule(message="manual rule set profile needs this field")],
    )


class ManualRuleSetProfileStore(Protocol):
    """Keeps manual rule set profiles by code."""

    def find(self, code: str) -> ManualRuleSetProfile | None: ...

    def save(self, item: ManualRuleSetProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRuleSetProfile]: ...


@dataclass
class MemoryManualRuleSetProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRuleSetProfile]
    order: list[str]

    def find(self, code: str) -> ManualRuleSetProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRuleSetProfile) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[ManualRuleSetProfile]:
        out: list[ManualRuleSetProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rule_set_profile_store() -> ManualRuleSetProfileStore:
    return MemoryManualRuleSetProfileStore(items={}, order=[])


@dataclass
class CachedManualRuleSetProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRuleSetProfileStore
    entries: dict[str, ManualRuleSetProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRuleSetProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRuleSetProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRuleSetProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRuleSetProfile]:
        return self.inner.list()


def new_cached_manual_rule_set_profile_store(
    inner: MemoryManualRuleSetProfileStore,
    ttl: int,
    clock: Clock,
) -> ManualRuleSetProfileStore:
    return CachedManualRuleSetProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRuleSetProfileQuery:
    """Selects manual rule set profiles. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRuleSetProfile) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRuleSetProfile]) -> list[ManualRuleSetProfile]:
        matched: list[ManualRuleSetProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rule_set_profiles(
    store: ManualRuleSetProfileStore,
    query: ManualRuleSetProfileQuery,
) -> list[ManualRuleSetProfile]:
    return query.apply(store.list())


@dataclass
class ManualRuleSetProfileReport:
    """Totals of manual rule set profiles by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_manual_rule_set_profile_report(
    title: str,
    items: list[ManualRuleSetProfile],
    clock: Clock,
) -> ManualRuleSetProfileReport:
    groups: dict[str, list[ManualRuleSetProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualRuleSetProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return ManualRuleSetProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualRuleSetProfileDesk:
    """Moves manual rule set profiles through their life cycle and keeps a journal of what it did."""

    store: ManualRuleSetProfileStore
    validator: ManualRuleSetProfileValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rule set profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualRuleSetProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rule set profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualRuleSetProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_rule_set_profile_desk(store: ManualRuleSetProfileStore, clock: Clock) -> ManualRuleSetProfileDesk:
    return ManualRuleSetProfileDesk(
        store=store,
        validator=default_manual_rule_set_profile_validator(),
        clock=clock,
        journal=[],
    )


def merge_manual_rule_set_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_rule_set_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-rule-set-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
