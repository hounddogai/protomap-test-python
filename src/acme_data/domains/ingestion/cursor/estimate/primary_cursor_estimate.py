"""Primary cursor estimates: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_profile.legacy_sync_run_profile import LegacySyncRunProfile
from acme_data.domains.ingestion.sync_run.run_profile.sync_run_assignment import sync_run_assignment_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCursorEstimateStatus(StrEnum):
    """Where a primary cursor estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryCursorEstimate:
    """A primary cursor estimate. Its code is unique within a tenant."""

    code: str
    title: str
    category: str
    quantity: int
    limit: int
    sample_rate: float
    revision: int
    status: PrimaryCursorEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCursorEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCursorEstimateStatus) -> bool:
        match self.status:
            case PrimaryCursorEstimateStatus.CREATED:
                match next_:
                    case PrimaryCursorEstimateStatus.VALIDATED | PrimaryCursorEstimateStatus.RETIRED:
                        return True
                return False
            case PrimaryCursorEstimateStatus.VALIDATED:
                match next_:
                    case PrimaryCursorEstimateStatus.RETIRED:
                        return True
                return False
            case PrimaryCursorEstimateStatus.PUBLISHED:
                match next_:
                    case PrimaryCursorEstimateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCursorEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cursor estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(self.sample_rate * float(self.quantity), 2)

    def copy(self) -> PrimaryCursorEstimate:
        return PrimaryCursorEstimate(
            code=self.code,
            title=self.title,
            category=self.category,
            quantity=self.quantity,
            limit=self.limit,
            sample_rate=self.sample_rate,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_cursor_estimate(code: str, title: str) -> PrimaryCursorEstimate:
    """Starts a primary cursor estimate in status created."""
    return PrimaryCursorEstimate(
        code=code,
        title=title,
        category="",
        quantity=0,
        limit=0,
        sample_rate=0.0,
        revision=0,
        status=PrimaryCursorEstimateStatus.CREATED,
    )


class PrimaryCursorEstimateRule(Protocol):
    """A rule a primary cursor estimate must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCursorEstimate) -> list[str]: ...


@dataclass
class PrimaryCursorEstimateSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCursorEstimate) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorEstimateCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryCursorEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryCursorEstimateLimitRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCursorEstimate) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorEstimateRequiredTitleRule:
    message: str

    def check(self, item: PrimaryCursorEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCursorEstimateCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorEstimate) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorEstimateValidator:
    """Runs every rule of a primary cursor estimate."""

    rules: list[PrimaryCursorEstimateRule]

    def validate(self, item: PrimaryCursorEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCursorEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCursorEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cursor_estimate_validator() -> PrimaryCursorEstimateValidator:
    return PrimaryCursorEstimateValidator(
        rules=[PrimaryCursorEstimateSampleRateRangeRule(min=6.9, max=2538.4), PrimaryCursorEstimateCodePrefixRule(prefix="ACM"), PrimaryCursorEstimateLimitRangeRule(min=32, max=255), PrimaryCursorEstimateRequiredTitleRule(message="primary cursor estimate needs this field"), PrimaryCursorEstimateCategoryLengthRule(max_length=255)],
    )


class PrimaryCursorEstimateStore(Protocol):
    """Keeps primary cursor estimates by code."""

    def find(self, code: str) -> PrimaryCursorEstimate | None: ...

    def save(self, item: PrimaryCursorEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCursorEstimate]: ...


@dataclass
class MemoryPrimaryCursorEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCursorEstimate]
    order: list[str]

    def find(self, code: str) -> PrimaryCursorEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCursorEstimate) -> None:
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

    def list(self) -> list[PrimaryCursorEstimate]:
        out: list[PrimaryCursorEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cursor_estimate_store() -> PrimaryCursorEstimateStore:
    return MemoryPrimaryCursorEstimateStore(items={}, order=[])


@dataclass
class CachedPrimaryCursorEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCursorEstimateStore
    entries: dict[str, PrimaryCursorEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCursorEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCursorEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCursorEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCursorEstimate]:
        return self.inner.list()


def new_cached_primary_cursor_estimate_store(
    inner: MemoryPrimaryCursorEstimateStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCursorEstimateStore:
    return CachedPrimaryCursorEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCursorEstimateQuery:
    """Selects primary cursor estimates. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCursorEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCursorEstimate]) -> list[PrimaryCursorEstimate]:
        matched: list[PrimaryCursorEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cursor_estimates(
    store: PrimaryCursorEstimateStore,
    query: PrimaryCursorEstimateQuery,
) -> list[PrimaryCursorEstimate]:
    return query.apply(store.list())


class PrimaryCursorEstimateFactor(Protocol):
    """One step of the primary cursor estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCursorEstimate, value: float) -> float: ...


@dataclass
class TieredPrimaryCursorEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCursorEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryPrimaryCursorEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryCursorEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryCursorEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryCursorEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryCursorEstimateEngine:
    """Runs the primary cursor estimate steps in order and keeps a trace of each."""

    steps: list[PrimaryCursorEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryCursorEstimate) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PrimaryCursorEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_cursor_estimate_engine(flags: Registry) -> PrimaryCursorEstimateEngine:
    return PrimaryCursorEstimateEngine(
        steps=[TieredPrimaryCursorEstimateAdjuster(bounds=[3040.0, 7508.0], rates=[0.87, 1.18]), CategoryPrimaryCursorEstimateAdjuster(factors={"west": 1.01}), FlaggedPrimaryCursorEstimateAdjuster(flags=flags, flag="primary-cursor-estimate-legacy", percent=-5.2)],
        trace=[],
        floor=1.1,
        ceiling=33707.8,
    )


@dataclass
class PrimaryCursorEstimateView:
    """How screens and exports show a primary cursor estimate."""

    code_text: str
    title: str
    category: str
    quantity: str
    limit: str
    sample_rate: str
    revision: str
    status_label: str


def to_primary_cursor_estimate_view(item: PrimaryCursorEstimate) -> PrimaryCursorEstimateView:
    return PrimaryCursorEstimateView(
        code_text=item.code,
        title=item.title,
        category=item.category,
        quantity=str(item.quantity),
        limit=str(item.limit),
        sample_rate=format(item.sample_rate, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_primary_cursor_estimate_views(items: list[PrimaryCursorEstimate]) -> list[PrimaryCursorEstimateView]:
    views: list[PrimaryCursorEstimateView] = []
    for item in items:
        views.append(to_primary_cursor_estimate_view(item))
    return views


def sum_primary_cursor_estimate_view(view: PrimaryCursorEstimateView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_limit = int(view.limit)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_quantity) + float(parsed_limit) + parsed_sample_rate


@dataclass
class PrimaryCursorEstimateReport:
    """Totals of primary cursor estimates by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_cursor_estimate_report(
    title: str,
    items: list[PrimaryCursorEstimate],
    clock: Clock,
) -> PrimaryCursorEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCursorEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryCursorEstimateDesk:
    """Moves primary cursor estimates through their life cycle and keeps a journal of what it did."""

    store: PrimaryCursorEstimateStore
    validator: PrimaryCursorEstimateValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryCursorEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCursorEstimateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCursorEstimateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor estimate {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_cursor_estimate_desk(
    store: PrimaryCursorEstimateStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryCursorEstimateDesk:
    return PrimaryCursorEstimateDesk(
        store=store,
        validator=default_primary_cursor_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_cursor_estimate_engine(flags),
    )


def probe_primary_cursor_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-cursor-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_cursor_estimate_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_cursor_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def primary_cursor_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91895.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91895.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_sync_run_profiles_for_estimate(items: list[LegacySyncRunProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_primary_cursor_estimates_from_profile(items: list[LegacySyncRunProfile]) -> list[PrimaryCursorEstimate]:
    out: list[PrimaryCursorEstimate] = []
    for item in items:
        derived = new_primary_cursor_estimate(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_primary_cursor_estimate(item: PrimaryCursorEstimate) -> float:
    return sync_run_assignment_weight(6, True)
