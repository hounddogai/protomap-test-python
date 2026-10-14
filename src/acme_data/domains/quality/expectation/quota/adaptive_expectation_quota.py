"""Adaptive expectation quotas: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.score.fallback_check_run_score import FallbackCheckRunScore
from acme_data.domains.quality.check_run.score.pending_check_run_rule import pending_check_run_rule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveExpectationQuotaStatus(StrEnum):
    """Where a adaptive expectation quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveExpectationQuota:
    """A adaptive expectation quota. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    amount: float
    floor_value: float
    ends_at: int
    attempts: int
    pinned: bool
    status: AdaptiveExpectationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExpectationQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExpectationQuotaStatus) -> bool:
        match self.status:
            case AdaptiveExpectationQuotaStatus.REQUESTED:
                match next_:
                    case AdaptiveExpectationQuotaStatus.GRANTED | AdaptiveExpectationQuotaStatus.EXPIRED:
                        return True
                return False
            case AdaptiveExpectationQuotaStatus.GRANTED:
                match next_:
                    case AdaptiveExpectationQuotaStatus.REVOKED | AdaptiveExpectationQuotaStatus.EXPIRED:
                        return True
                return False
            case AdaptiveExpectationQuotaStatus.REVOKED:
                match next_:
                    case AdaptiveExpectationQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveExpectationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive expectation quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) - float(self.ends_at), 2)

    def copy(self) -> AdaptiveExpectationQuota:
        return AdaptiveExpectationQuota(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            amount=self.amount,
            floor_value=self.floor_value,
            ends_at=self.ends_at,
            attempts=self.attempts,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_expectation_quota(code: str, name: str) -> AdaptiveExpectationQuota:
    """Starts a adaptive expectation quota in status requested."""
    return AdaptiveExpectationQuota(
        code=code,
        name=name,
        owner_team="",
        amount=0.0,
        floor_value=0.0,
        ends_at=0,
        attempts=0,
        pinned=False,
        status=AdaptiveExpectationQuotaStatus.REQUESTED,
    )


class AdaptiveExpectationQuotaRule(Protocol):
    """A rule a adaptive expectation quota must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveExpectationQuota) -> list[str]: ...


@dataclass
class AdaptiveExpectationQuotaRequiredOwnerTeamRule:
    message: str

    def check(self, item: AdaptiveExpectationQuota) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationQuotaCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveExpectationQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveExpectationQuotaAmountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveExpectationQuota) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveExpectationQuotaRequiredNameRule:
    message: str

    def check(self, item: AdaptiveExpectationQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveExpectationQuotaValidator:
    """Runs every rule of a adaptive expectation quota."""

    rules: list[AdaptiveExpectationQuotaRule]

    def validate(self, item: AdaptiveExpectationQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveExpectationQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveExpectationQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_expectation_quota_validator() -> AdaptiveExpectationQuotaValidator:
    return AdaptiveExpectationQuotaValidator(
        rules=[AdaptiveExpectationQuotaRequiredOwnerTeamRule(message="adaptive expectation quota needs an entry"), AdaptiveExpectationQuotaCodePrefixRule(prefix="REF"), AdaptiveExpectationQuotaAmountRangeRule(min=6.3, max=3275.6), AdaptiveExpectationQuotaRequiredNameRule(message="adaptive expectation quota needs this field")],
    )


class AdaptiveExpectationQuotaStore(Protocol):
    """Keeps adaptive expectation quotas by code."""

    def find(self, code: str) -> AdaptiveExpectationQuota | None: ...

    def save(self, item: AdaptiveExpectationQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveExpectationQuota]: ...


@dataclass
class MemoryAdaptiveExpectationQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveExpectationQuota]
    order: list[str]

    def find(self, code: str) -> AdaptiveExpectationQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveExpectationQuota) -> None:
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

    def list(self) -> list[AdaptiveExpectationQuota]:
        out: list[AdaptiveExpectationQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_expectation_quota_store() -> AdaptiveExpectationQuotaStore:
    return MemoryAdaptiveExpectationQuotaStore(items={}, order=[])


@dataclass
class CachedAdaptiveExpectationQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveExpectationQuotaStore
    entries: dict[str, AdaptiveExpectationQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveExpectationQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveExpectationQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveExpectationQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveExpectationQuota]:
        return self.inner.list()


def new_cached_adaptive_expectation_quota_store(
    inner: MemoryAdaptiveExpectationQuotaStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveExpectationQuotaStore:
    return CachedAdaptiveExpectationQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveExpectationQuotaQuery:
    """Selects adaptive expectation quotas. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveExpectationQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveExpectationQuota]) -> list[AdaptiveExpectationQuota]:
        matched: list[AdaptiveExpectationQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_expectation_quotas(
    store: AdaptiveExpectationQuotaStore,
    query: AdaptiveExpectationQuotaQuery,
) -> list[AdaptiveExpectationQuota]:
    return query.apply(store.list())


class AdaptiveExpectationQuotaFactor(Protocol):
    """One step of the adaptive expectation quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExpectationQuota, value: float) -> float: ...


@dataclass
class RoundingAdaptiveExpectationQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExpectationQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveExpectationQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExpectationQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamAdaptiveExpectationQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveExpectationQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAdaptiveExpectationQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveExpectationQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveExpectationQuotaEngine:
    """Runs the adaptive expectation quota steps in order and keeps a trace of each."""

    steps: list[AdaptiveExpectationQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveExpectationQuota) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveExpectationQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_expectation_quota_engine() -> AdaptiveExpectationQuotaEngine:
    return AdaptiveExpectationQuotaEngine(
        steps=[RoundingAdaptiveExpectationQuotaAdjuster(step=0.1), PercentAdaptiveExpectationQuotaAdjuster(percent=-1.9), OwnerTeamAdaptiveExpectationQuotaAdjuster(factors={"south": 1.0, "retail": 1.17}), MinimumAdaptiveExpectationQuotaAdjuster(minimum=29.9)],
        trace=[],
        floor=0.9,
        ceiling=33003.3,
    )


@dataclass
class AdaptiveExpectationQuotaReport:
    """Totals of adaptive expectation quotas by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_expectation_quota_report(
    title: str,
    items: list[AdaptiveExpectationQuota],
    clock: Clock,
) -> AdaptiveExpectationQuotaReport:
    groups: dict[str, list[AdaptiveExpectationQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveExpectationQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return AdaptiveExpectationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveExpectationQuotaWorkflow:
    """Moves adaptive expectation quotas through their life cycle and keeps a journal of what it did."""

    store: AdaptiveExpectationQuotaStore
    validator: AdaptiveExpectationQuotaValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveExpectationQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveExpectationQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveExpectationQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive expectation quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_expectation_quota_workflow(
    store: AdaptiveExpectationQuotaStore,
    clock: Clock,
) -> AdaptiveExpectationQuotaWorkflow:
    return AdaptiveExpectationQuotaWorkflow(
        store=store,
        validator=default_adaptive_expectation_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_expectation_quota_engine(),
    )


def merge_adaptive_expectation_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_expectation_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_fallback_check_run_scores_for_quota(items: list[FallbackCheckRunScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_adaptive_expectation_quotas_from_score(
    items: list[FallbackCheckRunScore],
) -> list[AdaptiveExpectationQuota]:
    out: list[AdaptiveExpectationQuota] = []
    for item in items:
        derived = new_adaptive_expectation_quota(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_adaptive_expectation_quota(item: AdaptiveExpectationQuota) -> str:
    return pending_check_run_rule_bucket(item.effective_exposure())
