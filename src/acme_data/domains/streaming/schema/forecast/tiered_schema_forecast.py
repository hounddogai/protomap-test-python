"""Tiered schema forecasts: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class TieredSchemaForecastStatus(StrEnum):
    """Where a tiered schema forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredSchemaForecast:
    """One tiered schema forecast, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    owner_team: str
    created_at: int
    job_id: str
    model_id: str
    timezone: str
    freshness_hours: int
    status: TieredSchemaForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaForecastStatus) -> bool:
        match self.status:
            case TieredSchemaForecastStatus.CREATED:
                match next_:
                    case TieredSchemaForecastStatus.VALIDATED | TieredSchemaForecastStatus.RETIRED:
                        return True
                return False
            case TieredSchemaForecastStatus.VALIDATED:
                match next_:
                    case TieredSchemaForecastStatus.PUBLISHED | TieredSchemaForecastStatus.RETIRED:
                        return True
                return False
            case TieredSchemaForecastStatus.PUBLISHED:
                return next_ == TieredSchemaForecastStatus.RETIRED
        return False

    def move_to(self, next_: TieredSchemaForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_load(self) -> float:
        return round(float(self.created_at) - float(self.ends_at), 2)

    def copy(self) -> TieredSchemaForecast:
        return TieredSchemaForecast(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            created_at=self.created_at,
            job_id=self.job_id,
            model_id=self.model_id,
            timezone=self.timezone,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_schema_forecast(code: str, title: str) -> TieredSchemaForecast:
    """Starts a tiered schema forecast in status created."""
    return TieredSchemaForecast(
        code=code,
        title=title,
        ends_at=0,
        owner_team="",
        created_at=0,
        job_id="",
        model_id="",
        timezone="",
        freshness_hours=0,
        status=TieredSchemaForecastStatus.CREATED,
    )


class TieredSchemaForecastRule(Protocol):
    """A rule a tiered schema forecast must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaForecast) -> list[str]: ...


@dataclass
class TieredSchemaForecastFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TieredSchemaForecast) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSchemaForecastCodeLengthRule:
    max_length: int

    def check(self, item: TieredSchemaForecast) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaForecastCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredSchemaForecast) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSchemaForecastJobIdLengthRule:
    max_length: int

    def check(self, item: TieredSchemaForecast) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaForecastAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredSchemaForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class TieredSchemaForecastValidator:
    """Runs every rule of a tiered schema forecast."""

    rules: list[TieredSchemaForecastRule]

    def validate(self, item: TieredSchemaForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredSchemaForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_forecast_validator() -> TieredSchemaForecastValidator:
    return TieredSchemaForecastValidator(
        rules=[TieredSchemaForecastFreshnessHoursRangeRule(min=32, max=3600), TieredSchemaForecastCodeLengthRule(max_length=86400), TieredSchemaForecastCreatedAtRangeRule(min=32, max=80), TieredSchemaForecastJobIdLengthRule(max_length=1000), TieredSchemaForecastAllowedCodeRule(allowed=["pending", "strict", "scheduled"])],
    )


def normalize_tiered_schema_forecast_code(code: str) -> str:
    """Puts a tiered schema forecast code in its canonical TSF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TSF-"):
        return clean
    return f"TSF-{clean.replace(' ', '-')}"


def classify_tiered_schema_forecast(score: float) -> str:
    """Names the band a tiered schema forecast score falls in."""
    if score < 6.9:
        return "low"
    if score < 23.5:
        return "high"
    if score < 37.6:
        return "medium"
    if score < 47.3:
        return "watch"
    return "critical"


def merge_tiered_schema_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
