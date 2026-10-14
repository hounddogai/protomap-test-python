"""Analysis requests: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.proposal.experiment_preference import (
    ExperimentPreference,
    experiment_preference_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisRequestStatus(StrEnum):
    """Where a analysis request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AnalysisRequest:
    """A analysis request. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    external_ref: str
    sample_rate: float
    null_ratio: float
    category: str
    feature_name: str
    notes: str
    status: AnalysisRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AnalysisRequestStatus) -> bool:
        match self.status:
            case AnalysisRequestStatus.PROPOSED:
                return next_ == AnalysisRequestStatus.APPROVED
            case AnalysisRequestStatus.APPROVED:
                return next_ == AnalysisRequestStatus.REJECTED or next_ == AnalysisRequestStatus.WITHDRAWN
            case AnalysisRequestStatus.REJECTED:
                return next_ == AnalysisRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: AnalysisRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'analysis request'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.sample_rate + self.accuracy, 2)

    def copy(self) -> AnalysisRequest:
        return AnalysisRequest(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            external_ref=self.external_ref,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            category=self.category,
            feature_name=self.feature_name,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_analysis_request(code: str, title: str) -> AnalysisRequest:
    """Starts a analysis request in status proposed."""
    return AnalysisRequest(
        code=code,
        title=title,
        accuracy=0.0,
        external_ref="",
        sample_rate=0.0,
        null_ratio=0.0,
        category="",
        feature_name="",
        notes="",
        status=AnalysisRequestStatus.PROPOSED,
    )


class AnalysisRequestRule(Protocol):
    """A rule a analysis request must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisRequest) -> list[str]: ...


@dataclass
class AnalysisRequestRequiredExternalRefRule:
    message: str

    def check(self, item: AnalysisRequest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisRequestCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisRequest) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class AnalysisRequestRequiredCodeRule:
    message: str

    def check(self, item: AnalysisRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisRequestValidator:
    """Runs every rule of a analysis request."""

    rules: list[AnalysisRequestRule]

    def validate(self, item: AnalysisRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_request_validator() -> AnalysisRequestValidator:
    return AnalysisRequestValidator(
        rules=[AnalysisRequestRequiredExternalRefRule(message="analysis request needs a value"), AnalysisRequestCodeLengthRule(max_length=16), AnalysisRequestSampleRateRangeRule(min=3.2, max=4460.3), AnalysisRequestRequiredCodeRule(message="analysis request needs an entry")],
    )


class AnalysisRequestStore(Protocol):
    """Keeps analysis requests by code."""

    def find(self, code: str) -> AnalysisRequest | None: ...

    def save(self, item: AnalysisRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisRequest]: ...


@dataclass
class MemoryAnalysisRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisRequest]
    order: list[str]

    def find(self, code: str) -> AnalysisRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisRequest) -> None:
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

    def list(self) -> list[AnalysisRequest]:
        out: list[AnalysisRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_request_store() -> AnalysisRequestStore:
    return MemoryAnalysisRequestStore(items={}, order=[])


@dataclass
class CachedAnalysisRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisRequestStore
    entries: dict[str, AnalysisRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisRequest]:
        return self.inner.list()


def new_cached_analysis_request_store(
    inner: MemoryAnalysisRequestStore,
    ttl: int,
    clock: Clock,
) -> AnalysisRequestStore:
    return CachedAnalysisRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisRequestQuery:
    """Selects analysis requests. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisRequest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisRequest]) -> list[AnalysisRequest]:
        matched: list[AnalysisRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_requests(store: AnalysisRequestStore, query: AnalysisRequestQuery) -> list[AnalysisRequest]:
    return query.apply(store.list())


class AnalysisRequestFactor(Protocol):
    """One step of the analysis request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisRequest, value: float) -> float: ...


@dataclass
class MinimumAnalysisRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAnalysisRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAnalysisRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AnalysisRequestAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: AnalysisRequest, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class AnalysisRequestEngine:
    """Runs the analysis request steps in order and keeps a trace of each."""

    steps: list[AnalysisRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisRequest) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_request_engine() -> AnalysisRequestEngine:
    return AnalysisRequestEngine(
        steps=[MinimumAnalysisRequestAdjuster(minimum=6.7), PercentAnalysisRequestAdjuster(percent=-18.5), TieredAnalysisRequestAdjuster(bounds=[1448.0, 4031.0, 7658.0, 9016.0], rates=[0.98, 1.09, 1.01, 1.16]), AnalysisRequestAccuracyOffsetAdjuster(weight=0.81)],
        trace=[],
        floor=4.4,
        ceiling=49051.8,
    )


@dataclass
class AnalysisRequestReport:
    """Totals of analysis requests by category."""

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


def build_analysis_request_report(title: str, items: list[AnalysisRequest], clock: Clock) -> AnalysisRequestReport:
    groups: dict[str, list[AnalysisRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return AnalysisRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisRequestDesk:
    """Moves analysis requests through their life cycle and keeps a journal of what it did."""

    store: AnalysisRequestStore
    validator: AnalysisRequestValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis request {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisRequestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisRequestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_analysis_request_desk(store: AnalysisRequestStore, clock: Clock) -> AnalysisRequestDesk:
    return AnalysisRequestDesk(
        store=store,
        validator=default_analysis_request_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_request_engine(),
    )


def probe_analysis_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def analysis_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def analysis_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_experiment_preferences_for_request(items: list[ExperimentPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_analysis_requests_from_preference(items: list[ExperimentPreference]) -> list[AnalysisRequest]:
    out: list[AnalysisRequest] = []
    for item in items:
        derived = new_analysis_request(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_analysis_request(item: AnalysisRequest) -> str:
    return experiment_preference_bucket(item.adjusted_value())
