"""FleetWatch — an unattended fleet-monitoring watchdog agent.

The agent polls a monitoring API, evaluates every node against a fixed,
deterministic safety policy, performs only pre-approved sandbox remediation
(service restarts, rate-limited), and escalates anything hostile or ambiguous
to a human via an outbox file. Every observation, decision and action is
written to a JSONL audit trail. A kill switch (STOP file or environment
variable) stops the loop cleanly within seconds.

No LLM is involved in any decision. See AGENT.md for details.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
