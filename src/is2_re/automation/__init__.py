"""Automation core (1.5.0): the domain command registry behind the MCP module.

Layers: this package holds the semantic commands (``Controller``); ``ipc.py``
marshals HTTP/JSON requests from the stdio MCP proxy into the GUI thread; the
``modules/mcp`` package is the thin stdio server the AI client talks to.
"""
from .controller import ERROR_CODES, AutomationError, Controller, Tool

__all__ = ["Controller", "AutomationError", "Tool", "ERROR_CODES"]
