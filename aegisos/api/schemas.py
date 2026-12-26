from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AgentCreate(BaseModel):
    name: str = Field(min_length=1)
    description: str | None = None


class AgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    status: str
    created_at: datetime


class ExecutionCreate(BaseModel):
    task_input: str = Field(min_length=1)
    memory_eligible: bool = False
    priority: int = Field(default=2, ge=0, le=3)


class ExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    task_input: str
    task_output: str | None
    status: str
    memory_eligible: bool = False
    created_at: datetime
    completed_at: datetime | None


class RuntimesResponse(BaseModel):
    active_count: int
    active_agent_ids: list[int]


class RecoveryResponse(BaseModel):
    execution_id: int
    status: str
    restored_step: int


class SchedulerStatusResponse(BaseModel):
    queued_tasks: int
    running_tasks: int
    active_llm_calls: int
    active_tool_calls: int
    max_concurrent_llm_calls: int
    max_concurrent_tool_calls: int


class ExecutionEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    execution_id: int
    event_type: str
    timestamp: datetime
    details: dict[str, object]


class PaginatedExecutionsResponse(BaseModel):
    items: list[ExecutionResponse]
    total: int
    limit: int
    offset: int


class AuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    execution_id: int
    tool_name: str
    decision: str
    reason: str
    created_at: datetime


class PaginatedAuditResponse(BaseModel):
    items: list[AuditLogResponse]
    total: int
    limit: int
    offset: int


class ApprovalResponse(BaseModel):
    request_id: str
    agent_id: int
    execution_id: int
    tool_name: str
    risk_level: str
    arguments: dict[str, object]
    created_at: str
    expires_at: str
    status: str


class ResolutionRequest(BaseModel):
    action: str = Field(pattern="^(confirm_completed|authorize_retry|abort)$")
    output: str | None = None
    acknowledge_uncertainty: bool = False
