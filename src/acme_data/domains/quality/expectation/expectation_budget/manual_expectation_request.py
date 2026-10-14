"""Manual expectation requests: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_audit.quarantine_summary import QuarantineSummary
from acme_data.domains.quality.quarantine.quarantine_audit.tiered_quarantine_bundle import (
    normalize_tiered_quarantine_bundle_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualExpectationRequestStatus(StrEnum):
    """Where a manual expectation request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualExpectationRequest:
    """A manual expectation request. Its code is unique within a tenant."""

    code: str
    name: str
    score: float
    pinned: bool
    sample_rate: float
    status: ManualExpectationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExpectationRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualExpectationRequestStatus) -> bool:
        match self.status:
            case ManualExpectationRequestStatus.PROPOSED:
                return next_ == ManualExpectationRequestStatus.REJECTED
            case ManualExpectationRequestStatus.APPROVED:
                return next_ == ManualExpectationRequestStatus.WITHDRAWN
            case ManualExpectationRequestStatus.REJECTED:
                match next_:
                    case ManualExpectationRequestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualExpectationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual expectation request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual expectation request'} {self.code}"

    def effective_value(self) -> float:
        return round(self.sample_rate * self.score, 2)

    def copy(self) -> ManualExpectationRequest:
        return ManualExpectationRequest(
            code=self.code,
            name=self.name,
            score=self.score,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_expectation_request(code: str, name: str) -> ManualExpectationRequest:
    """Starts a manual expectation request in status proposed."""
    return ManualExpectationRequest(
        code=code,
        name=name,
        score=0.0,
        pinned=False,
        sample_rate=0.0,
        status=ManualExpectationRequestStatus.PROPOSED,
    )


class ManualExpectationRequestRule(Protocol):
    """A rule a manual expectation request must pass. Check returns its problems, or none."""

    def check(self, item: ManualExpectationRequest) -> list[str]: ...


@dataclass
class ManualExpectationRequestCodeLengthRule:
    max_length: int

    def check(self, item: ManualExpectationRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExpectationRequestNameLengthRule:
    max_length: int

    def check(self, item: ManualExpectationRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExpectationRequestPinnedGuardRule:
    limit: float

    def check(self, item: ManualExpectationRequest) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualExpectationRequestCodePrefixRule:
    prefix: str

    def check(self, item: ManualExpectationRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualExpectationRequestValidator:
    """Runs every rule of a manual expectation request."""

    rules: list[ManualExpectationRequestRule]

    def validate(self, item: ManualExpectationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualExpectationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExpectationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_expectation_request_validator() -> ManualExpectationRequestValidator:
    return ManualExpectationRequestValidator(
        rules=[ManualExpectationRequestCodeLengthRule(max_length=80), ManualExpectationRequestNameLengthRule(max_length=16), ManualExpectationRequestPinnedGuardRule(limit=9.4), ManualExpectationRequestCodePrefixRule(prefix="ACM")],
    )


class ManualExpectationRequestStore(Protocol):
    """Keeps manual expectation requests by code."""

    def find(self, code: str) -> ManualExpectationRequest | None: ...

    def save(self, item: ManualExpectationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExpectationRequest]: ...


@dataclass
class MemoryManualExpectationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExpectationRequest]
    order: list[str]

    def find(self, code: str) -> ManualExpectationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExpectationRequest) -> None:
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

    def list(self) -> list[ManualExpectationRequest]:
        out: list[ManualExpectationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_expectation_request_store() -> ManualExpectationRequestStore:
    return MemoryManualExpectationRequestStore(items={}, order=[])


@dataclass
class CachedManualExpectationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExpectationRequestStore
    entries: dict[str, ManualExpectationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExpectationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExpectationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExpectationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExpectationRequest]:
        return self.inner.list()


def new_cached_manual_expectation_request_store(
    inner: MemoryManualExpectationRequestStore,
    ttl: int,
    clock: Clock,
) -> ManualExpectationRequestStore:
    return CachedManualExpectationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExpectationRequestQuery:
    """Selects manual expectation requests. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExpectationRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExpectationRequest]) -> list[ManualExpectationRequest]:
        matched: list[ManualExpectationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_expectation_requests(
    store: ManualExpectationRequestStore,
    query: ManualExpectationRequestQuery,
) -> list[ManualExpectationRequest]:
    return query.apply(store.list())


class ManualExpectationRequestAdjuster(Protocol):
    """One step of the manual expectation request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualExpectationRequest, value: float) -> float: ...


@dataclass
class PercentManualExpectationRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualExpectationRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameManualExpectationRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualExpectationRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualExpectationRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualExpectationRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedManualExpectationRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualExpectationRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualExpectationRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualExpectationRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumManualExpectationRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualExpectationRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualExpectationRequestEngine:
    """Runs the manual expectation request steps in order and keeps a trace of each."""

    steps: list[ManualExpectationRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualExpectationRequest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualExpectationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_expectation_request_engine(flags: Registry) -> ManualExpectationRequestEngine:
    return ManualExpectationRequestEngine(
        steps=[PercentManualExpectationRequestAdjuster(percent=10.2), NameManualExpectationRequestAdjuster(factors={"central": 1.05, "south": 1.08, "retail": 0.92}), RoundingManualExpectationRequestAdjuster(step=0.05), FlaggedManualExpectationRequestAdjuster(flags=flags, flag="manual-expectation-request-strict", percent=7.8), CapManualExpectationRequestAdjuster(cap=28990.0), MinimumManualExpectationRequestAdjuster(minimum=2.4)],
        trace=[],
        floor=3.3,
        ceiling=83196.1,
    )


@dataclass
class ManualExpectationRequestView:
    """How screens and exports show a manual expectation request."""

    code: str
    name: str
    score: str
    pinned_text: str
    sample_rate_text: str
    status_label: str


def to_manual_expectation_request_view(item: ManualExpectationRequest) -> ManualExpectationRequestView:
    return ManualExpectationRequestView(
        code=item.code,
        name=truncate(item.name, 120),
        score=format(item.score, ".2f"),
        pinned_text=f"{item.pinned}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_expectation_request_views(
    items: list[ManualExpectationRequest],
) -> list[ManualExpectationRequestView]:
    views: list[ManualExpectationRequestView] = []
    for item in items:
        views.append(to_manual_expectation_request_view(item))
    return views


def sum_manual_expectation_request_view(view: ManualExpectationRequestView) -> float:
    parsed_score = float(view.score)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_score + parsed_sample_rate


@dataclass
class ManualExpectationRequestReport:
    """Totals of manual expectation requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_manual_expectation_request_report(
    title: str,
    items: list[ManualExpectationRequest],
    clock: Clock,
) -> ManualExpectationRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualExpectationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualExpectationRequestCoordinator:
    """Moves manual expectation requests through their life cycle and keeps a journal of what it did."""

    store: ManualExpectationRequestStore
    validator: ManualExpectationRequestValidator
    clock: Clock
    journal: list[str]
    engine: ManualExpectationRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExpectationRequestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExpectationRequestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_expectation_request_coordinator(
    store: ManualExpectationRequestStore,
    clock: Clock,
    flags: Registry,
) -> ManualExpectationRequestCoordinator:
    return ManualExpectationRequestCoordinator(
        store=store,
        validator=default_manual_expectation_request_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_expectation_request_engine(flags),
    )


def classify_manual_expectation_request(score: float) -> str:
    """Names the band a manual expectation request score falls in."""
    if score < 27.8:
        return "elevated"
    if score < 53.1:
        return "high"
    if score < 66.9:
        return "low"
    if score < 69.0:
        return "ok"
    return "watch"


def normalize_manual_expectation_request_code(code: str) -> str:
    """Puts a manual expectation request code in its canonical MER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MER-"):
        return clean
    return f"MER-{clean.replace(' ', '-')}"


def manual_expectation_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_quarantine_summaries_for_request(items: list[QuarantineSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_manual_expectation_requests_from_summary(
    items: list[QuarantineSummary],
) -> list[ManualExpectationRequest]:
    out: list[ManualExpectationRequest] = []
    for item in items:
        derived = new_manual_expectation_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_manual_expectation_request(item: ManualExpectationRequest) -> str:
    return normalize_tiered_quarantine_bundle_code(item.code)
