"""Default feature view quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultFeatureViewQuotaStatus(StrEnum):
    """Where a default feature view quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultFeatureViewQuota:
    """A default feature view quota. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    source: str
    margin: float
    ends_at: int
    external_ref: str
    grace_days: int
    sequence: int
    score: float
    status: DefaultFeatureViewQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultFeatureViewQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultFeatureViewQuotaStatus) -> bool:
        match self.status:
            case DefaultFeatureViewQuotaStatus.PROPOSED:
                return next_ == DefaultFeatureViewQuotaStatus.APPROVED or next_ == DefaultFeatureViewQuotaStatus.WITHDRAWN
            case DefaultFeatureViewQuotaStatus.APPROVED:
                match next_:
                    case DefaultFeatureViewQuotaStatus.WITHDRAWN:
                        return True
                return False
            case DefaultFeatureViewQuotaStatus.REJECTED:
                match next_:
                    case DefaultFeatureViewQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultFeatureViewQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default feature view quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default feature view quota'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.ends_at) + float(self.grace_days), 2)

    def copy(self) -> DefaultFeatureViewQuota:
        return DefaultFeatureViewQuota(
            code=self.code,
            title=self.title,
            visible=self.visible,
            source=self.source,
            margin=self.margin,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            sequence=self.sequence,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_feature_view_quota(code: str, title: str) -> DefaultFeatureViewQuota:
    """Starts a default feature view quota in status proposed."""
    return DefaultFeatureViewQuota(
        code=code,
        title=title,
        visible=False,
        source="",
        margin=0.0,
        ends_at=0,
        external_ref="",
        grace_days=0,
        sequence=0,
        score=0.0,
        status=DefaultFeatureViewQuotaStatus.PROPOSED,
    )


class DefaultFeatureViewQuotaRule(Protocol):
    """A rule a default feature view quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultFeatureViewQuota) -> list[str]: ...


@dataclass
class DefaultFeatureViewQuotaCodeLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewQuotaVisibleGuardRule:
    limit: float

    def check(self, item: DefaultFeatureViewQuota) -> list[str]:
        if item.visible and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while visible"]
        return []


@dataclass
class DefaultFeatureViewQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultFeatureViewQuota) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class DefaultFeatureViewQuotaExternalRefLengthRule:
    max_length: int

    def check(self, item: DefaultFeatureViewQuota) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultFeatureViewQuotaCodePrefixRule:
    prefix: str

    def check(self, item: DefaultFeatureViewQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultFeatureViewQuotaValidator:
    """Runs every rule of a default feature view quota."""

    rules: list[DefaultFeatureViewQuotaRule]

    def validate(self, item: DefaultFeatureViewQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultFeatureViewQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultFeatureViewQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_feature_view_quota_validator() -> DefaultFeatureViewQuotaValidator:
    return DefaultFeatureViewQuotaValidator(
        rules=[DefaultFeatureViewQuotaCodeLengthRule(max_length=3600), DefaultFeatureViewQuotaVisibleGuardRule(limit=2.0), DefaultFeatureViewQuotaGraceDaysRangeRule(min=32, max=3600), DefaultFeatureViewQuotaExternalRefLengthRule(max_length=64), DefaultFeatureViewQuotaCodePrefixRule(prefix="ACM")],
    )


class DefaultFeatureViewQuotaStore(Protocol):
    """Keeps default feature view quotas by code."""

    def find(self, code: str) -> DefaultFeatureViewQuota | None: ...

    def save(self, item: DefaultFeatureViewQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultFeatureViewQuota]: ...


@dataclass
class MemoryDefaultFeatureViewQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultFeatureViewQuota]
    order: list[str]

    def find(self, code: str) -> DefaultFeatureViewQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultFeatureViewQuota) -> None:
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

    def list(self) -> list[DefaultFeatureViewQuota]:
        out: list[DefaultFeatureViewQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_feature_view_quota_store() -> DefaultFeatureViewQuotaStore:
    return MemoryDefaultFeatureViewQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultFeatureViewQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultFeatureViewQuotaStore
    entries: dict[str, DefaultFeatureViewQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultFeatureViewQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultFeatureViewQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultFeatureViewQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultFeatureViewQuota]:
        return self.inner.list()


def new_cached_default_feature_view_quota_store(
    inner: MemoryDefaultFeatureViewQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultFeatureViewQuotaStore:
    return CachedDefaultFeatureViewQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultFeatureViewQuotaQuery:
    """Selects default feature view quotas. Empty fields match all."""

    source: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultFeatureViewQuota) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultFeatureViewQuota]) -> list[DefaultFeatureViewQuota]:
        matched: list[DefaultFeatureViewQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_feature_view_quotas(
    store: DefaultFeatureViewQuotaStore,
    query: DefaultFeatureViewQuotaQuery,
) -> list[DefaultFeatureViewQuota]:
    return query.apply(store.list())


class DefaultFeatureViewQuotaModifier(Protocol):
    """One step of the default feature view quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultFeatureViewQuota, value: float) -> float: ...


@dataclass
class CapDefaultFeatureViewQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultFeatureViewQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultFeatureViewQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultFeatureViewQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultFeatureViewQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultFeatureViewQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultFeatureViewQuotaMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: DefaultFeatureViewQuota, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class DefaultFeatureViewQuotaEngine:
    """Runs the default feature view quota steps in order and keeps a trace of each."""

    steps: list[DefaultFeatureViewQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultFeatureViewQuota) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DefaultFeatureViewQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_feature_view_quota_engine(flags: Registry) -> DefaultFeatureViewQuotaEngine:
    return DefaultFeatureViewQuotaEngine(
        steps=[CapDefaultFeatureViewQuotaAdjuster(cap=37151.0), PercentDefaultFeatureViewQuotaAdjuster(percent=15.4), FlaggedDefaultFeatureViewQuotaAdjuster(flags=flags, flag="default-feature-view-quota-tiered", percent=-6.5), DefaultFeatureViewQuotaMarginOffsetAdjuster(weight=1.78)],
        trace=[],
        floor=3.3,
        ceiling=82711.2,
    )


@dataclass
class DefaultFeatureViewQuotaReport:
    """Totals of default feature view quotas by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_feature_view_quota_report(
    title: str,
    items: list[DefaultFeatureViewQuota],
    clock: Clock,
) -> DefaultFeatureViewQuotaReport:
    groups: dict[str, list[DefaultFeatureViewQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultFeatureViewQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return DefaultFeatureViewQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultFeatureViewQuotaDesk:
    """Moves default feature view quotas through their life cycle and keeps a journal of what it did."""

    store: DefaultFeatureViewQuotaStore
    validator: DefaultFeatureViewQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DefaultFeatureViewQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default feature view quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultFeatureViewQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default feature view quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultFeatureViewQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default feature view quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_feature_view_quota_desk(
    store: DefaultFeatureViewQuotaStore,
    clock: Clock,
    flags: Registry,
) -> DefaultFeatureViewQuotaDesk:
    return DefaultFeatureViewQuotaDesk(
        store=store,
        validator=default_default_feature_view_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_default_feature_view_quota_engine(flags),
    )


def probe_default_feature_view_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-feature-view-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_feature_view_quota_code(code: str) -> str:
    """Puts a default feature view quota code in its canonical DFVQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DFVQ-"):
        return clean
    return f"DFVQ-{clean.replace(' ', '-')}"


def default_feature_view_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def default_feature_view_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15951.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15951.0:
            break
        spent += amount
        accepted += 1
    return accepted
