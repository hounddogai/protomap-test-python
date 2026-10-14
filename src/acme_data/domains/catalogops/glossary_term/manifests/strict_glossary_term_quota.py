"""Strict glossary term quotas: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictGlossaryTermQuotaStatus(StrEnum):
    """Where a strict glossary term quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictGlossaryTermQuota:
    """A strict glossary term quota as the glossary term team keeps it."""

    code: str
    name: str
    margin: float
    source: str
    bytes_scanned: int
    row_count: int
    rate: float
    status: StrictGlossaryTermQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictGlossaryTermQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictGlossaryTermQuotaStatus) -> bool:
        match self.status:
            case StrictGlossaryTermQuotaStatus.DRAFT:
                match next_:
                    case StrictGlossaryTermQuotaStatus.PENDING | StrictGlossaryTermQuotaStatus.CLOSED:
                        return True
                return False
            case StrictGlossaryTermQuotaStatus.PENDING:
                match next_:
                    case StrictGlossaryTermQuotaStatus.SUSPENDED:
                        return True
                return False
            case StrictGlossaryTermQuotaStatus.ACTIVE:
                return next_ == StrictGlossaryTermQuotaStatus.SUSPENDED or next_ == StrictGlossaryTermQuotaStatus.CLOSED
            case StrictGlossaryTermQuotaStatus.SUSPENDED:
                match next_:
                    case StrictGlossaryTermQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictGlossaryTermQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict glossary term quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(float(self.row_count) - float(self.bytes_scanned), 2)

    def copy(self) -> StrictGlossaryTermQuota:
        return StrictGlossaryTermQuota(
            code=self.code,
            name=self.name,
            margin=self.margin,
            source=self.source,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_glossary_term_quota(code: str, name: str) -> StrictGlossaryTermQuota:
    """Starts a strict glossary term quota in status draft."""
    return StrictGlossaryTermQuota(
        code=code,
        name=name,
        margin=0.0,
        source="",
        bytes_scanned=0,
        row_count=0,
        rate=0.0,
        status=StrictGlossaryTermQuotaStatus.DRAFT,
    )


class StrictGlossaryTermQuotaRule(Protocol):
    """A rule a strict glossary term quota must pass. Check returns its problems, or none."""

    def check(self, item: StrictGlossaryTermQuota) -> list[str]: ...


@dataclass
class StrictGlossaryTermQuotaRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictGlossaryTermQuota) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class StrictGlossaryTermQuotaCodePrefixRule:
    prefix: str

    def check(self, item: StrictGlossaryTermQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictGlossaryTermQuotaAllowedSourceRule:
    allowed: list[str]

    def check(self, item: StrictGlossaryTermQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is above maximum"]
        return []


@dataclass
class StrictGlossaryTermQuotaMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictGlossaryTermQuota) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StrictGlossaryTermQuotaValidator:
    """Runs every rule of a strict glossary term quota."""

    rules: list[StrictGlossaryTermQuotaRule]

    def validate(self, item: StrictGlossaryTermQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictGlossaryTermQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictGlossaryTermQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_glossary_term_quota_validator() -> StrictGlossaryTermQuotaValidator:
    return StrictGlossaryTermQuotaValidator(
        rules=[StrictGlossaryTermQuotaRateRangeRule(min=9.4, max=3222.0), StrictGlossaryTermQuotaCodePrefixRule(prefix="X"), StrictGlossaryTermQuotaAllowedSourceRule(allowed=["weighted", "fallback"]), StrictGlossaryTermQuotaMarginRangeRule(min=5.1, max=2549.3)],
    )


class StrictGlossaryTermQuotaStep(Protocol):
    """One step of the strict glossary term quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictGlossaryTermQuota, value: float) -> float: ...


@dataclass
class CapStrictGlossaryTermQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictGlossaryTermQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStrictGlossaryTermQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictGlossaryTermQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictGlossaryTermQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictGlossaryTermQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictGlossaryTermQuotaEngine:
    """Runs the strict glossary term quota steps in order and keeps a trace of each."""

    steps: list[StrictGlossaryTermQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictGlossaryTermQuota) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[StrictGlossaryTermQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_glossary_term_quota_engine() -> StrictGlossaryTermQuotaEngine:
    return StrictGlossaryTermQuotaEngine(
        steps=[CapStrictGlossaryTermQuotaAdjuster(cap=15822.0), MinimumStrictGlossaryTermQuotaAdjuster(minimum=41.5), TieredStrictGlossaryTermQuotaAdjuster(bounds=[165.0, 9492.0], rates=[0.86, 0.86])],
        trace=[],
        floor=0.4,
        ceiling=7866.2,
    )


@dataclass
class StrictGlossaryTermQuotaView:
    """How screens and exports show a strict glossary term quota."""

    code: str
    name: str
    margin_text: str
    source: str
    bytes_scanned: str
    row_count: str
    rate: str
    status_label: str


def to_strict_glossary_term_quota_view(item: StrictGlossaryTermQuota) -> StrictGlossaryTermQuotaView:
    return StrictGlossaryTermQuotaView(
        code=item.code,
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        source=item.source,
        bytes_scanned=str(item.bytes_scanned),
        row_count=str(item.row_count),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_glossary_term_quota_views(items: list[StrictGlossaryTermQuota]) -> list[StrictGlossaryTermQuotaView]:
    views: list[StrictGlossaryTermQuotaView] = []
    for item in items:
        views.append(to_strict_glossary_term_quota_view(item))
    return views


def sum_strict_glossary_term_quota_view(view: StrictGlossaryTermQuotaView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_row_count = int(view.row_count)
    return parsed_margin + float(parsed_bytes_scanned) + float(parsed_row_count)


@dataclass
class StrictGlossaryTermQuotaReport:
    """Totals of strict glossary term quotas by source."""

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


def build_strict_glossary_term_quota_report(
    title: str,
    items: list[StrictGlossaryTermQuota],
    clock: Clock,
) -> StrictGlossaryTermQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return StrictGlossaryTermQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_glossary_term_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def strict_glossary_term_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_strict_glossary_term_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-glossary-term-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
