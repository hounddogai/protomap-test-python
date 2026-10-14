"""Primary idle cluster targets: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.proposal.idle_cluster_proposal import classify_idle_cluster_proposal
from acme_data.domains.costops.idle_cluster.proposal.idle_cluster_score import IdleClusterScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryIdleClusterTargetStatus(StrEnum):
    """Where a primary idle cluster target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryIdleClusterTarget:
    """The record of a primary idle cluster target and its current status."""

    code: str
    label: str
    country: str
    duration_minutes: int
    title: str
    ratio: float
    owner_team: str
    bytes_scanned: int
    sample_rate: float
    status: PrimaryIdleClusterTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIdleClusterTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIdleClusterTargetStatus) -> bool:
        match self.status:
            case PrimaryIdleClusterTargetStatus.OPEN:
                match next_:
                    case PrimaryIdleClusterTargetStatus.RESOLVED | PrimaryIdleClusterTargetStatus.ARCHIVED:
                        return True
                return False
            case PrimaryIdleClusterTargetStatus.IN_REVIEW:
                return next_ == PrimaryIdleClusterTargetStatus.REOPENED
            case PrimaryIdleClusterTargetStatus.RESOLVED:
                return next_ == PrimaryIdleClusterTargetStatus.REOPENED or next_ == PrimaryIdleClusterTargetStatus.ARCHIVED
            case PrimaryIdleClusterTargetStatus.REOPENED:
                return next_ == PrimaryIdleClusterTargetStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryIdleClusterTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary idle cluster target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.bytes_scanned), 2)

    def copy(self) -> PrimaryIdleClusterTarget:
        return PrimaryIdleClusterTarget(
            code=self.code,
            label=self.label,
            country=self.country,
            duration_minutes=self.duration_minutes,
            title=self.title,
            ratio=self.ratio,
            owner_team=self.owner_team,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_primary_idle_cluster_target(code: str, label: str) -> PrimaryIdleClusterTarget:
    """Starts a primary idle cluster target in status open."""
    return PrimaryIdleClusterTarget(
        code=code,
        label=label,
        country="",
        duration_minutes=0,
        title="",
        ratio=0.0,
        owner_team="",
        bytes_scanned=0,
        sample_rate=0.0,
        status=PrimaryIdleClusterTargetStatus.OPEN,
    )


class PrimaryIdleClusterTargetRule(Protocol):
    """A rule a primary idle cluster target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryIdleClusterTarget) -> list[str]: ...


@dataclass
class PrimaryIdleClusterTargetAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: PrimaryIdleClusterTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is too long"]
        return []


@dataclass
class PrimaryIdleClusterTargetCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterTargetTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryIdleClusterTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryIdleClusterTargetRequiredCodeRule:
    message: str

    def check(self, item: PrimaryIdleClusterTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryIdleClusterTargetRatioRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryIdleClusterTarget) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class PrimaryIdleClusterTargetValidator:
    """Runs every rule of a primary idle cluster target."""

    rules: list[PrimaryIdleClusterTargetRule]

    def validate(self, item: PrimaryIdleClusterTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryIdleClusterTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryIdleClusterTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_idle_cluster_target_validator() -> PrimaryIdleClusterTargetValidator:
    return PrimaryIdleClusterTargetValidator(
        rules=[PrimaryIdleClusterTargetAllowedOwnerTeamRule(allowed=["legacy"]), PrimaryIdleClusterTargetCodeLengthRule(max_length=120), PrimaryIdleClusterTargetTitleLengthRule(max_length=1000), PrimaryIdleClusterTargetRequiredCodeRule(message="primary idle cluster target needs an entry"), PrimaryIdleClusterTargetRatioRangeRule(min=2.0, max=4736.5)],
    )


class PrimaryIdleClusterTargetStore(Protocol):
    """Keeps primary idle cluster targets by code."""

    def find(self, code: str) -> PrimaryIdleClusterTarget | None: ...

    def save(self, item: PrimaryIdleClusterTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryIdleClusterTarget]: ...


@dataclass
class MemoryPrimaryIdleClusterTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryIdleClusterTarget]
    order: list[str]

    def find(self, code: str) -> PrimaryIdleClusterTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryIdleClusterTarget) -> None:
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

    def list(self) -> list[PrimaryIdleClusterTarget]:
        out: list[PrimaryIdleClusterTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_idle_cluster_target_store() -> PrimaryIdleClusterTargetStore:
    return MemoryPrimaryIdleClusterTargetStore(items={}, order=[])


@dataclass
class CachedPrimaryIdleClusterTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryIdleClusterTargetStore
    entries: dict[str, PrimaryIdleClusterTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryIdleClusterTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryIdleClusterTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryIdleClusterTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryIdleClusterTarget]:
        return self.inner.list()


def new_cached_primary_idle_cluster_target_store(
    inner: MemoryPrimaryIdleClusterTargetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryIdleClusterTargetStore:
    return CachedPrimaryIdleClusterTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryIdleClusterTargetQuery:
    """Selects primary idle cluster targets. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryIdleClusterTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryIdleClusterTarget]) -> list[PrimaryIdleClusterTarget]:
        matched: list[PrimaryIdleClusterTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_idle_cluster_targets(
    store: PrimaryIdleClusterTargetStore,
    query: PrimaryIdleClusterTargetQuery,
) -> list[PrimaryIdleClusterTarget]:
    return query.apply(store.list())


class PrimaryIdleClusterTargetModifier(Protocol):
    """One step of the primary idle cluster target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryIdleClusterTarget, value: float) -> float: ...


@dataclass
class TieredPrimaryIdleClusterTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryIdleClusterTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryIdleClusterTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryIdleClusterTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryIdleClusterTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryIdleClusterTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryIdleClusterTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryIdleClusterTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryIdleClusterTargetEngine:
    """Runs the primary idle cluster target steps in order and keeps a trace of each."""

    steps: list[PrimaryIdleClusterTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryIdleClusterTarget) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PrimaryIdleClusterTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_idle_cluster_target_engine() -> PrimaryIdleClusterTargetEngine:
    return PrimaryIdleClusterTargetEngine(
        steps=[TieredPrimaryIdleClusterTargetAdjuster(bounds=[1169.0, 5027.0, 6542.0], rates=[1.09, 1.07, 0.9]), PercentPrimaryIdleClusterTargetAdjuster(percent=11.4), CapPrimaryIdleClusterTargetAdjuster(cap=1113.0), RoundingPrimaryIdleClusterTargetAdjuster(step=5.0)],
        trace=[],
        floor=3.1,
        ceiling=21631.1,
    )


@dataclass
class PrimaryIdleClusterTargetReport:
    """Totals of primary idle cluster targets by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_primary_idle_cluster_target_report(
    title: str,
    items: list[PrimaryIdleClusterTarget],
    clock: Clock,
) -> PrimaryIdleClusterTargetReport:
    groups: dict[str, list[PrimaryIdleClusterTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryIdleClusterTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return PrimaryIdleClusterTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryIdleClusterTargetManager:
    """Moves primary idle cluster targets through their life cycle and keeps a journal of what it did."""

    store: PrimaryIdleClusterTargetStore
    validator: PrimaryIdleClusterTargetValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryIdleClusterTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster target {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryIdleClusterTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryIdleClusterTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary idle cluster target {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_primary_idle_cluster_target_manager(
    store: PrimaryIdleClusterTargetStore,
    clock: Clock,
) -> PrimaryIdleClusterTargetManager:
    return PrimaryIdleClusterTargetManager(
        store=store,
        validator=default_primary_idle_cluster_target_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_idle_cluster_target_engine(),
    )


def primary_idle_cluster_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def primary_idle_cluster_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1622.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1622.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_primary_idle_cluster_target(score: float) -> str:
    """Names the band a primary idle cluster target score falls in."""
    if score < 13.0:
        return "elevated"
    if score < 67.4:
        return "watch"
    return "high"


def summarize_idle_cluster_scores_for_target(items: list[IdleClusterScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_primary_idle_cluster_targets_from_score(items: list[IdleClusterScore]) -> list[PrimaryIdleClusterTarget]:
    out: list[PrimaryIdleClusterTarget] = []
    for item in items:
        derived = new_primary_idle_cluster_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_primary_idle_cluster_target(item: PrimaryIdleClusterTarget) -> str:
    return classify_idle_cluster_proposal(item.weighted_load())
