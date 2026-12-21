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


class ExecutionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    task_input: str
    task_output: str | None
    status: str
    created_at: datetime
    completed_at: datetime | None


class RuntimesResponse(BaseModel):
    active_count: int
    active_agent_ids: list[int]


class RecoveryResponse(BaseModel):
    execution_id: int
    status: str
    restored_step: int
