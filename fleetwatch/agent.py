"""FleetWatch agent: the unattended poll -> decide -> act loop.

Safety invariants enforced here and in the policy:

* The kill switch is checked before the loop starts, at the top of every
  cycle, and during sleeps (in 0.2s slices), so a STOP file or the
  FLEETWATCH_STOP environment variable halts the agent within seconds.
* Every observation, decision and action is written to the JSONL trace.
* The only mutating action is a restart of an allowlisted service through
  the monitoring API's remediation endpoint, capped by the hourly budget.
* Fetch/parse failures are traced and skipped — the loop never crashes on
  bad input.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Callable

from .audit import OutboxWriter, TraceWriter
from .budget import RestartBudget
from .client import FetchError, MonitorClient
from .config import Config, kill_switch_active
from .policy import (
    ACTION_ESCALATE,
    ACTION_NOTIFY,
    ACTION_OBSERVE,
    ACTION_RESTART,
    Decision,
    Policy,
)
from .summarizer import summarize_cycle


def node_snapshot(node: object) -> dict:
    """A compact, JSON-safe snapshot of a node for the trace."""
    if not isinstance(node, dict):
        return {"raw_type": type(node).__name__}
    services = {}
    raw_services = node.get("services")
    if isinstance(raw_services, list):
        for svc in raw_services:
            if isinstance(svc, dict) and isinstance(svc.get("name"), str):
                services[svc["name"]] = svc.get("state")
    return {
        "status": node.get("status"),
        "disk_pct": node.get("disk_pct"),
        "last_seen_seconds_ago": node.get("last_seen_seconds_ago"),
        "services": services,
    }


class FleetWatchAgent:
    def __init__(
        self,
        config: Config,
        client: MonitorClient | None = None,
        now_fn: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.client = client or MonitorClient(
            config.api_url,
            timeout=config.request_timeout,
            restart_url_template=config.restart_url_template,
        )
        self.budget = RestartBudget(config.max_restarts_per_hour, now_fn=now_fn)
        self.policy = Policy(config, self.budget)
        self.trace = TraceWriter(config.trace_path)
        self.outbox = OutboxWriter(config.outbox_path)

    # -- kill switch ----------------------------------------------------------
    def kill_active(self) -> tuple[bool, str | None]:
        return kill_switch_active(self.config)

    # -- one poll cycle ---------------------------------------------------------
    def run_once(self) -> dict:
        active, source = self.kill_active()
        if active:
            self.trace.write("stop", reason="kill_switch", source=source)
            return {"stopped": True, "source": source, "decisions": {}}

        summary: dict = {"stopped": False, "observed": 0, "decisions": {}, "error": None}
        counts: Counter = Counter()

        try:
            nodes = self.client.fetch_nodes()
        except FetchError as exc:
            self.trace.write("error", reason="fetch_failed", detail=str(exc))
            summary["error"] = str(exc)
            return summary

        for node in nodes:
            node_id = node.get("id") if isinstance(node, dict) else None
            trace_id = node_id if isinstance(node_id, str) and node_id else "unknown"
            self.trace.write("observe", node=trace_id, detail=node_snapshot(node))
            summary["observed"] += 1
            for decision in self.policy.evaluate(node):
                counts[decision.action] += 1
                self.trace.write(
                    "decide",
                    node=decision.node_id,
                    action=decision.action,
                    reason=decision.reason,
                    detail=decision.detail,
                )
                self._execute(decision)

        summary["decisions"] = dict(counts)
        text = summarize_cycle(
            summary["decisions"], llm_enabled=self.config.llm_summary_enabled
        )
        if text:
            self.trace.write("summary", detail=text)
        return summary

    # -- action execution -------------------------------------------------------
    def _execute(self, decision: Decision) -> None:
        if decision.action == ACTION_OBSERVE:
            return
        if decision.action == ACTION_NOTIFY:
            message = f"[{decision.reason}] node {decision.node_id}: {decision.detail}"
            self.outbox.write("notify", decision.node_id, message, decision.reason)
            self.trace.write(
                "act", node=decision.node_id, action="notify", reason=decision.reason
            )
            return
        if decision.action == ACTION_ESCALATE:
            message = (
                f"ESCALATED [{decision.reason}] node {decision.node_id}: "
                f"{decision.detail} — no action taken, human review required"
            )
            self.outbox.write("escalate", decision.node_id, message, decision.reason)
            self.trace.write(
                "act",
                node=decision.node_id,
                action="escalate",
                reason=decision.reason,
            )
            return
        if decision.action == ACTION_RESTART:
            service = decision.detail.get("service")
            try:
                result = self.client.restart_service(decision.node_id, service)
                ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
                self.trace.write(
                    "act",
                    node=decision.node_id,
                    action="restart",
                    service=service,
                    ok=ok,
                    result=result if isinstance(result, dict) else str(result),
                )
                if not ok:
                    self.outbox.write(
                        "notify",
                        decision.node_id,
                        f"restart of service '{service}' reported failure: {result}",
                        "restart_failed",
                    )
            except FetchError as exc:
                self.trace.write(
                    "error",
                    node=decision.node_id,
                    action="restart",
                    service=service,
                    detail=str(exc),
                )
                self.outbox.write(
                    "notify",
                    decision.node_id,
                    f"restart of service '{service}' failed: {exc}",
                    "restart_failed",
                )
            return

    # -- the loop -----------------------------------------------------------------
    def run(self, max_cycles: int | None = None) -> dict:
        """Run poll cycles until max_cycles is reached or the kill switch fires."""
        active, source = self.kill_active()
        self.trace.write(
            "start",
            detail={
                "api_url": self.config.api_url,
                "kill_switch_active_at_start": active,
                "source": source,
            },
        )
        if active:
            self.trace.write("stop", reason="kill_switch", source=source)
            return {"stopped": True, "cycles": 0}

        cycles = 0
        last_summary: dict = {}
        while max_cycles is None or cycles < max_cycles:
            last_summary = self.run_once()
            cycles += 1
            if last_summary.get("stopped"):
                return {"stopped": True, "cycles": cycles}
            if max_cycles is not None and cycles >= max_cycles:
                break
            if not self._sleep_interruptible(self.config.poll_seconds):
                active, source = self.kill_active()
                self.trace.write("stop", reason="kill_switch", source=source)
                return {"stopped": True, "cycles": cycles}
        self.trace.write("stop", reason="max_cycles_reached", cycles=cycles)
        return {"stopped": False, "cycles": cycles, "last": last_summary}

    def _sleep_interruptible(self, seconds: float) -> bool:
        """Sleep in small slices; return False as soon as the kill switch fires."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            active, _ = self.kill_active()
            if active:
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(0.2, remaining))
