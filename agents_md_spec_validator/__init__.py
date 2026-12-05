"""AGENTS.md Spec Validator: structural, hygiene, glob, conflict, and token checks."""
from .core import (
    AgentsMdReport,
    AgentsMdValidationError,
    AgentsMdValidator,
    CommandFinding,
    DirectiveConflict,
    SectionNode,
    Severity,
    ValidationIssue,
)

__version__ = "0.1.0"
__all__ = [
    "AgentsMdReport",
    "AgentsMdValidationError",
    "AgentsMdValidator",
    "CommandFinding",
    "DirectiveConflict",
    "SectionNode",
    "Severity",
    "ValidationIssue",
]
