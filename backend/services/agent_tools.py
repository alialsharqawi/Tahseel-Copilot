"""Compatibility exports for the T-044 production agent tools."""

from services.domain_tools import (
    register_agent_tools,
    register_domain_tools,
    register_production_tools,
)

__all__ = [
    "register_agent_tools",
    "register_domain_tools",
    "register_production_tools",
]
