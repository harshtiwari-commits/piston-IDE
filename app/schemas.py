"""Pydantic request/response schemas for the station and admin APIs."""

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------
# auth
# --------------------------------------------------------------------------
class AdminLoginRequest(BaseModel):
    password: str


class StationLoginRequest(BaseModel):
    station_code: str


# --------------------------------------------------------------------------
# admin: events / batches / teams / stations
# --------------------------------------------------------------------------
class EventCreate(BaseModel):
    name: str


class BatchCreate(BaseModel):
    number: int
    label: str = ""


class TeamCreate(BaseModel):
    team_code: str
    name: str = ""
    batch_id: str | None = None


class StationCreate(BaseModel):
    number: int
    problem_id: str


# --------------------------------------------------------------------------
# admin: problems / tests
# --------------------------------------------------------------------------
class StarterCodeIn(BaseModel):
    language: str
    source: str = ""


class TestCaseIn(BaseModel):
    input: str = ""
    expected_output: str = ""
    is_public: bool = False
    comparison_mode: str = "exact"
    float_tolerance: float | None = None


class ProblemCreate(BaseModel):
    title: str = ""
    statement: str
    type: str = "programming"
    points: int = 100
    languages: list[str] = Field(default_factory=list)
    time_limit_ms: int = 2000
    memory_limit_bytes: int = 256 * 1024 * 1024
    starter_code: list[StarterCodeIn] = Field(default_factory=list)
    test_cases: list[TestCaseIn] = Field(default_factory=list)


class ProblemUpdate(BaseModel):
    title: str | None = None
    statement: str | None = None
    type: str | None = None
    points: int | None = None
    languages: list[str] | None = None
    time_limit_ms: int | None = None
    memory_limit_bytes: int | None = None


class TestCaseUpdate(BaseModel):
    input: str | None = None
    expected_output: str | None = None
    is_public: bool | None = None
    comparison_mode: str | None = None
    float_tolerance: float | None = None


# --------------------------------------------------------------------------
# station
# --------------------------------------------------------------------------
class DraftPutRequest(BaseModel):
    source: str
    revision: int


class RunRequest(BaseModel):
    language: str
    source: str | None = None  # defaults to the saved draft/starter code
    stdin: str = ""
    request_key: str


class SubmitRequest(BaseModel):
    language: str
    source: str | None = None  # defaults to the saved draft/starter code
    request_key: str
