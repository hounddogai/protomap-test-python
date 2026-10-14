"""Strict check run quotas: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.adaptive_set_slot.default_rule_set_forecast import (
    default_rule_set_forecast_bucket,
)
from acme_data.domains.quality.rule_set.adaptive_set_slot.weighted_rule_set_tier import WeightedRuleSetTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCheckRunQuotaStatus(StrEnum):
    """Where a strict check run quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictCheckRunQuota:
    """A strict check run quota. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    floor_value: float
    notes: str
    limit: int
    external_ref: str
    status: StrictCheckRunQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCheckRunQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictCheckRunQuotaStatus) -> bool:
        match self.status:
            case StrictCheckRunQuotaStatus.IDLE:
                match next_:
                    case StrictCheckRunQuotaStatus.READY | StrictCheckRunQuotaStatus.STOPPED:
                        return True
                return False
            case StrictCheckRunQuotaStatus.WARMING:
                return next_ == StrictCheckRunQuotaStatus.DRAINING or next_ == StrictCheckRunQuotaStatus.STOPPED
            case StrictCheckRunQuotaStatus.READY:
                return next_ == StrictCheckRunQuotaStatus.DRAINING or next_ == StrictCheckRunQuotaStatus.STOPPED
            case StrictCheckRunQuotaStatus.DRAINING:
                match next_:
                    case StrictCheckRunQuotaStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCheckRunQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict check run quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict check run quota'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.floor_value - float(self.limit), 2)

    def copy(self) -> StrictCheckRunQuota:
        return StrictCheckRunQuota(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            floor_value=self.floor_value,
            notes=self.notes,
            limit=self.limit,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_check_run_quota(code: str, label: str) -> StrictCheckRunQuota:
    """Starts a strict check run quota in status idle."""
    return StrictCheckRunQuota(
        code=code,
        label=label,
        maximum=0.0,
        floor_value=0.0,
        notes="",
        limit=0,
        external_ref="",
        status=StrictCheckRunQuotaStatus.IDLE,
    )


class StrictCheckRunQuotaRule(Protocol):
    """A rule a strict check run quota must pass. Check returns its problems, or none."""

    def check(self, item: StrictCheckRunQuota) -> list[str]: ...


@dataclass
class StrictCheckRunQuotaRequiredLabelRule:
    message: str

    def check(self, item: StrictCheckRunQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCheckRunQuotaFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StrictCheckRunQuota) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StrictCheckRunQuotaNotesLengthRule:
    max_length: int

    def check(self, item: StrictCheckRunQuota) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCheckRunQuotaRequiredExternalRefRule:
    message: str

    def check(self, item: StrictCheckRunQuota) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCheckRunQuotaRequiredCodeRule:
    message: str

    def check(self, item: StrictCheckRunQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCheckRunQuotaExternalRefLengthRule:
    max_length: int

    def check(self, item: StrictCheckRunQuota) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCheckRunQuotaValidator:
    """Runs every rule of a strict check run quota."""

    rules: list[StrictCheckRunQuotaRule]

    def validate(self, item: StrictCheckRunQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictCheckRunQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCheckRunQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_check_run_quota_validator() -> StrictCheckRunQuotaValidator:
    return StrictCheckRunQuotaValidator(
        rules=[StrictCheckRunQuotaRequiredLabelRule(message="strict check run quota needs a value"), StrictCheckRunQuotaFloorValueRangeRule(min=4.7, max=3426.0), StrictCheckRunQuotaNotesLengthRule(max_length=3600), StrictCheckRunQuotaRequiredExternalRefRule(message="strict check run quota needs this field"), StrictCheckRunQuotaRequiredCodeRule(message="strict check run quota needs this field"), StrictCheckRunQuotaExternalRefLengthRule(max_length=3600)],
    )


class StrictCheckRunQuotaStore(Protocol):
    """Keeps strict check run quotas by code."""

    def find(self, code: str) -> StrictCheckRunQuota | None: ...

    def save(self, item: StrictCheckRunQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCheckRunQuota]: ...


@dataclass
class MemoryStrictCheckRunQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCheckRunQuota]
    order: list[str]

    def find(self, code: str) -> StrictCheckRunQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCheckRunQuota) -> None:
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

    def list(self) -> list[StrictCheckRunQuota]:
        out: list[StrictCheckRunQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_check_run_quota_store() -> StrictCheckRunQuotaStore:
    return MemoryStrictCheckRunQuotaStore(items={}, order=[])


@dataclass
class CachedStrictCheckRunQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCheckRunQuotaStore
    entries: dict[str, StrictCheckRunQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCheckRunQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCheckRunQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCheckRunQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCheckRunQuota]:
        return self.inner.list()


def new_cached_strict_check_run_quota_store(
    inner: MemoryStrictCheckRunQuotaStore,
    ttl: int,
    clock: Clock,
) -> StrictCheckRunQuotaStore:
    return CachedStrictCheckRunQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCheckRunQuotaQuery:
    """Selects strict check run quotas. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCheckRunQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCheckRunQuota]) -> list[StrictCheckRunQuota]:
        matched: list[StrictCheckRunQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_check_run_quotas(
    store: StrictCheckRunQuotaStore,
    query: StrictCheckRunQuotaQuery,
) -> list[StrictCheckRunQuota]:
    return query.apply(store.list())


@dataclass
class StrictCheckRunQuotaReport:
    """Totals of strict check run quotas by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_strict_check_run_quota_report(
    title: str,
    items: list[StrictCheckRunQuota],
    clock: Clock,
) -> StrictCheckRunQuotaReport:
    groups: dict[str, list[StrictCheckRunQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictCheckRunQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return StrictCheckRunQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictCheckRunQuotaDesk:
    """Moves strict check run quotas through their life cycle and keeps a journal of what it did."""

    store: StrictCheckRunQuotaStore
    validator: StrictCheckRunQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict check run quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictCheckRunQuotaStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict check run quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictCheckRunQuotaStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_strict_check_run_quota_desk(store: StrictCheckRunQuotaStore, clock: Clock) -> StrictCheckRunQuotaDesk:
    return StrictCheckRunQuotaDesk(
        store=store,
        validator=default_strict_check_run_quota_validator(),
        clock=clock,
        journal=[],
    )


def strict_check_run_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8398.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8398.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_strict_check_run_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-check-run-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_rule_set_tiers_for_quota(items: list[WeightedRuleSetTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_strict_check_run_quotas_from_tier(items: list[WeightedRuleSetTier]) -> list[StrictCheckRunQuota]:
    out: list[StrictCheckRunQuota] = []
    for item in items:
        derived = new_strict_check_run_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_strict_check_run_quota(item: StrictCheckRunQuota) -> str:
    return default_rule_set_forecast_bucket(item.weighted_volume())
