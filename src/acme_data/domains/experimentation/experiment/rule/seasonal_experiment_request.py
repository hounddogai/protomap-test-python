"""Seasonal experiment requests: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.summary.metric_rollup import MetricRollup
from acme_data.domains.experimentation.metric.summary.strict_metric_ledger import strict_metric_ledger_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExperimentRequestStatus(StrEnum):
    """Where a seasonal experiment request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalExperimentRequest:
    """A seasonal experiment request as the experiment team keeps it."""

    code: str
    name: str
    window_days: int
    version: int
    score: float
    created_at: int
    ceiling: float
    region: str
    status: SeasonalExperimentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentRequestStatus) -> bool:
        match self.status:
            case SeasonalExperimentRequestStatus.DRAFT:
                return next_ == SeasonalExperimentRequestStatus.ACTIVE
            case SeasonalExperimentRequestStatus.PENDING:
                return next_ == SeasonalExperimentRequestStatus.CLOSED
            case SeasonalExperimentRequestStatus.ACTIVE:
                match next_:
                    case SeasonalExperimentRequestStatus.SUSPENDED:
                        return True
                return False
            case SeasonalExperimentRequestStatus.SUSPENDED:
                match next_:
                    case SeasonalExperimentRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExperimentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(self.score - float(self.window_days), 2)

    def copy(self) -> SeasonalExperimentRequest:
        return SeasonalExperimentRequest(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            version=self.version,
            score=self.score,
            created_at=self.created_at,
            ceiling=self.ceiling,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_experiment_request(code: str, name: str) -> SeasonalExperimentRequest:
    """Starts a seasonal experiment request in status draft."""
    return SeasonalExperimentRequest(
        code=code,
        name=name,
        window_days=0,
        version=0,
        score=0.0,
        created_at=0,
        ceiling=0.0,
        region="",
        status=SeasonalExperimentRequestStatus.DRAFT,
    )


class SeasonalExperimentRequestRule(Protocol):
    """A rule a seasonal experiment request must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentRequest) -> list[str]: ...


@dataclass
class SeasonalExperimentRequestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentRequest) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentRequestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentRequestAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalExperimentRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class SeasonalExperimentRequestVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentRequest) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentRequestScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalExperimentRequest) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentRequestRegionLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentRequest) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentRequestValidator:
    """Runs every rule of a seasonal experiment request."""

    rules: list[SeasonalExperimentRequestRule]

    def validate(self, item: SeasonalExperimentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExperimentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_request_validator() -> SeasonalExperimentRequestValidator:
    return SeasonalExperimentRequestValidator(
        rules=[SeasonalExperimentRequestCreatedAtRangeRule(min=120, max=86400), SeasonalExperimentRequestCodeLengthRule(max_length=1000), SeasonalExperimentRequestAllowedNameRule(allowed=["pending"]), SeasonalExperimentRequestVersionRangeRule(min=80, max=3600), SeasonalExperimentRequestScoreRangeRule(min=4.6, max=4604.6), SeasonalExperimentRequestRegionLengthRule(max_length=80)],
    )


class SeasonalExperimentRequestStore(Protocol):
    """Keeps seasonal experiment requests by code."""

    def find(self, code: str) -> SeasonalExperimentRequest | None: ...

    def save(self, item: SeasonalExperimentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentRequest]: ...


@dataclass
class MemorySeasonalExperimentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentRequest]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentRequest) -> None:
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

    def list(self) -> list[SeasonalExperimentRequest]:
        out: list[SeasonalExperimentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_request_store() -> SeasonalExperimentRequestStore:
    return MemorySeasonalExperimentRequestStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentRequestStore
    entries: dict[str, SeasonalExperimentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentRequest]:
        return self.inner.list()


def new_cached_seasonal_experiment_request_store(
    inner: MemorySeasonalExperimentRequestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentRequestStore:
    return CachedSeasonalExperimentRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentRequestQuery:
    """Selects seasonal experiment requests. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentRequest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentRequest]) -> list[SeasonalExperimentRequest]:
        matched: list[SeasonalExperimentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_requests(
    store: SeasonalExperimentRequestStore,
    query: SeasonalExperimentRequestQuery,
) -> list[SeasonalExperimentRequest]:
    return query.apply(store.list())


class SeasonalExperimentRequestStep(Protocol):
    """One step of the seasonal experiment request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExperimentRequest, value: float) -> float: ...


@dataclass
class MinimumSeasonalExperimentRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExperimentRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalExperimentRequestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalExperimentRequest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RegionSeasonalExperimentRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: SeasonalExperimentRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSeasonalExperimentRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExperimentRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalExperimentRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExperimentRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalExperimentRequestEngine:
    """Runs the seasonal experiment request steps in order and keeps a trace of each."""

    steps: list[SeasonalExperimentRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalExperimentRequest) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[SeasonalExperimentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_experiment_request_engine() -> SeasonalExperimentRequestEngine:
    return SeasonalExperimentRequestEngine(
        steps=[MinimumSeasonalExperimentRequestAdjuster(minimum=20.6), SeasonalExperimentRequestScoreOffsetAdjuster(weight=1.11), RegionSeasonalExperimentRequestAdjuster(factors={"retail": 1.39}), RoundingSeasonalExperimentRequestAdjuster(step=1.0), CapSeasonalExperimentRequestAdjuster(cap=16494.0)],
        trace=[],
        floor=0.3,
        ceiling=50144.2,
    )


@dataclass
class SeasonalExperimentRequestView:
    """How screens and exports show a seasonal experiment request."""

    code: str
    name_text: str
    window_days_text: str
    version_text: str
    score: str
    created_at_text: str
    ceiling_text: str
    region: str
    status_label: str


def to_seasonal_experiment_request_view(item: SeasonalExperimentRequest) -> SeasonalExperimentRequestView:
    return SeasonalExperimentRequestView(
        code=item.code,
        name_text=item.name,
        window_days_text=str(item.window_days),
        version_text=str(item.version),
        score=format(item.score, ".2f"),
        created_at_text=str(item.created_at),
        ceiling_text=format(item.ceiling, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_experiment_request_views(
    items: list[SeasonalExperimentRequest],
) -> list[SeasonalExperimentRequestView]:
    views: list[SeasonalExperimentRequestView] = []
    for item in items:
        views.append(to_seasonal_experiment_request_view(item))
    return views


def sum_seasonal_experiment_request_view(view: SeasonalExperimentRequestView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_version = int(view.version_text)
    parsed_score = float(view.score)
    return float(parsed_window_days) + float(parsed_version) + parsed_score


@dataclass
class SeasonalExperimentRequestReport:
    """Totals of seasonal experiment requests by region."""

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


def build_seasonal_experiment_request_report(
    title: str,
    items: list[SeasonalExperimentRequest],
    clock: Clock,
) -> SeasonalExperimentRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalExperimentRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExperimentRequestDesk:
    """Moves seasonal experiment requests through their life cycle and keeps a journal of what it did."""

    store: SeasonalExperimentRequestStore
    validator: SeasonalExperimentRequestValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExperimentRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment request {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExperimentRequestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExperimentRequestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment request {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_experiment_request_desk(
    store: SeasonalExperimentRequestStore,
    clock: Clock,
) -> SeasonalExperimentRequestDesk:
    return SeasonalExperimentRequestDesk(
        store=store,
        validator=default_seasonal_experiment_request_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_experiment_request_engine(),
    )


def normalize_seasonal_experiment_request_code(code: str) -> str:
    """Puts a seasonal experiment request code in its canonical SER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SER-"):
        return clean
    return f"SER-{clean.replace(' ', '-')}"


def seasonal_experiment_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2002.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2002.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_seasonal_experiment_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-experiment-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_metric_rollups_for_request(items: list[MetricRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_experiment_requests_from_rollup(items: list[MetricRollup]) -> list[SeasonalExperimentRequest]:
    out: list[SeasonalExperimentRequest] = []
    for item in items:
        derived = new_seasonal_experiment_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_seasonal_experiment_request(item: SeasonalExperimentRequest) -> str:
    return strict_metric_ledger_bucket(item.projected_exposure())
