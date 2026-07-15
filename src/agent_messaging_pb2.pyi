# mypy: ignore-errors
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class ExecutionContext(_message.Message):
    __slots__ = ("session_id", "trace_id", "timestamp", "metadata")
    class MetadataEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    SESSION_ID_FIELD_NUMBER: _ClassVar[int]
    TRACE_ID_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    METADATA_FIELD_NUMBER: _ClassVar[int]
    session_id: str
    trace_id: str
    timestamp: int
    metadata: _containers.ScalarMap[str, str]
    def __init__(self, session_id: _Optional[str] = ..., trace_id: _Optional[str] = ..., timestamp: _Optional[int] = ..., metadata: _Optional[_Mapping[str, str]] = ...) -> None: ...

class AgentTaskRequest(_message.Message):
    __slots__ = ("task_id", "context", "agent_type", "instruction", "serialized_input", "timeout_seconds", "priority")
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    AGENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    INSTRUCTION_FIELD_NUMBER: _ClassVar[int]
    SERIALIZED_INPUT_FIELD_NUMBER: _ClassVar[int]
    TIMEOUT_SECONDS_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    task_id: str
    context: ExecutionContext
    agent_type: str
    instruction: str
    serialized_input: bytes
    timeout_seconds: int
    priority: int
    def __init__(self, task_id: _Optional[str] = ..., context: _Optional[_Union[ExecutionContext, _Mapping]] = ..., agent_type: _Optional[str] = ..., instruction: _Optional[str] = ..., serialized_input: _Optional[bytes] = ..., timeout_seconds: _Optional[int] = ..., priority: _Optional[int] = ...) -> None: ...

class AgentTaskResponse(_message.Message):
    __slots__ = ("task_id", "context", "status", "error_message", "serialized_output", "execution_duration_ms", "tokens_consumed")
    class Status(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        STATUS_UNSPECIFIED: _ClassVar[AgentTaskResponse.Status]
        STATUS_SUCCESS: _ClassVar[AgentTaskResponse.Status]
        STATUS_PARTIAL_SUCCESS: _ClassVar[AgentTaskResponse.Status]
        STATUS_FAILED: _ClassVar[AgentTaskResponse.Status]
        STATUS_TIMEOUT: _ClassVar[AgentTaskResponse.Status]
        STATUS_ACCEPTED: _ClassVar[AgentTaskResponse.Status]
    STATUS_UNSPECIFIED: AgentTaskResponse.Status
    STATUS_SUCCESS: AgentTaskResponse.Status
    STATUS_PARTIAL_SUCCESS: AgentTaskResponse.Status
    STATUS_FAILED: AgentTaskResponse.Status
    STATUS_TIMEOUT: AgentTaskResponse.Status
    STATUS_ACCEPTED: AgentTaskResponse.Status
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    CONTEXT_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    ERROR_MESSAGE_FIELD_NUMBER: _ClassVar[int]
    SERIALIZED_OUTPUT_FIELD_NUMBER: _ClassVar[int]
    EXECUTION_DURATION_MS_FIELD_NUMBER: _ClassVar[int]
    TOKENS_CONSUMED_FIELD_NUMBER: _ClassVar[int]
    task_id: str
    context: ExecutionContext
    status: AgentTaskResponse.Status
    error_message: str
    serialized_output: bytes
    execution_duration_ms: int
    tokens_consumed: int
    def __init__(self, task_id: _Optional[str] = ..., context: _Optional[_Union[ExecutionContext, _Mapping]] = ..., status: _Optional[_Union[AgentTaskResponse.Status, str]] = ..., error_message: _Optional[str] = ..., serialized_output: _Optional[bytes] = ..., execution_duration_ms: _Optional[int] = ..., tokens_consumed: _Optional[int] = ...) -> None: ...

class AgentHeartbeat(_message.Message):
    __slots__ = ("agent_id", "current_task_id", "progress_percentage", "timestamp", "current_status_message")
    AGENT_ID_FIELD_NUMBER: _ClassVar[int]
    CURRENT_TASK_ID_FIELD_NUMBER: _ClassVar[int]
    PROGRESS_PERCENTAGE_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    CURRENT_STATUS_MESSAGE_FIELD_NUMBER: _ClassVar[int]
    agent_id: str
    current_task_id: str
    progress_percentage: float
    timestamp: int
    current_status_message: str
    def __init__(self, agent_id: _Optional[str] = ..., current_task_id: _Optional[str] = ..., progress_percentage: _Optional[float] = ..., timestamp: _Optional[int] = ..., current_status_message: _Optional[str] = ...) -> None: ...

class HeartbeatAcknowledgement(_message.Message):
    __slots__ = ("agent_id", "accepted", "timestamp")
    AGENT_ID_FIELD_NUMBER: _ClassVar[int]
    ACCEPTED_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    agent_id: str
    accepted: bool
    timestamp: int
    def __init__(self, agent_id: _Optional[str] = ..., accepted: _Optional[bool] = ..., timestamp: _Optional[int] = ...) -> None: ...

class TaskEventRequest(_message.Message):
    __slots__ = ("task_id",)
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    task_id: str
    def __init__(self, task_id: _Optional[str] = ...) -> None: ...

class TaskEvent(_message.Message):
    __slots__ = ("task_id", "event_type", "sequence", "timestamp", "payload", "tokens_consumed")
    class EventType(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
        __slots__ = ()
        EVENT_TYPE_UNSPECIFIED: _ClassVar[TaskEvent.EventType]
        EVENT_TYPE_STATUS: _ClassVar[TaskEvent.EventType]
        EVENT_TYPE_TOKEN_USAGE: _ClassVar[TaskEvent.EventType]
        EVENT_TYPE_OUTPUT: _ClassVar[TaskEvent.EventType]
        EVENT_TYPE_ERROR: _ClassVar[TaskEvent.EventType]
        EVENT_TYPE_COMPLETED: _ClassVar[TaskEvent.EventType]
    EVENT_TYPE_UNSPECIFIED: TaskEvent.EventType
    EVENT_TYPE_STATUS: TaskEvent.EventType
    EVENT_TYPE_TOKEN_USAGE: TaskEvent.EventType
    EVENT_TYPE_OUTPUT: TaskEvent.EventType
    EVENT_TYPE_ERROR: TaskEvent.EventType
    EVENT_TYPE_COMPLETED: TaskEvent.EventType
    TASK_ID_FIELD_NUMBER: _ClassVar[int]
    EVENT_TYPE_FIELD_NUMBER: _ClassVar[int]
    SEQUENCE_FIELD_NUMBER: _ClassVar[int]
    TIMESTAMP_FIELD_NUMBER: _ClassVar[int]
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    TOKENS_CONSUMED_FIELD_NUMBER: _ClassVar[int]
    task_id: str
    event_type: TaskEvent.EventType
    sequence: int
    timestamp: int
    payload: bytes
    tokens_consumed: int
    def __init__(self, task_id: _Optional[str] = ..., event_type: _Optional[_Union[TaskEvent.EventType, str]] = ..., sequence: _Optional[int] = ..., timestamp: _Optional[int] = ..., payload: _Optional[bytes] = ..., tokens_consumed: _Optional[int] = ...) -> None: ...
