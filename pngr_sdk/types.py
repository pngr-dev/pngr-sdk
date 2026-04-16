from enum import Enum


class ActionType(str, Enum):
    APPROVAL = "approval"
    QUESTION = "question"
    ERROR = "error"
    COMPLETION = "completion"
    REVIEW = "review"


class Priority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"
