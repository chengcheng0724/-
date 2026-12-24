"""Pure-stdlib deterministic policy calculation & labor-law guardrail package."""

from .calculator import (
    calc_attendance,
    calc_disciplinary_escalation,
    calc_leave_and_annual_leave,
    calc_overtime,
    calc_year_end_bonus,
    dify_main,
)
from .config import PolicyConfig, get_pending_hr_confirmations
from .guardrails import (
    GUARDRAIL_REGISTRY,
    ComplianceGuardrail,
    build_guardrail,
    detect_guardrails_from_text,
)

__all__ = [
    "PolicyConfig",
    "get_pending_hr_confirmations",
    "ComplianceGuardrail",
    "GUARDRAIL_REGISTRY",
    "build_guardrail",
    "detect_guardrails_from_text",
    "calc_attendance",
    "calc_leave_and_annual_leave",
    "calc_overtime",
    "calc_disciplinary_escalation",
    "calc_year_end_bonus",
    "dify_main",
]
