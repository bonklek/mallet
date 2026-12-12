#!/usr/bin/env python3
"""Bounded exhaustive BFS state-space invariant checker for src/escrow.py.

Mirrors specs/Escrow.tla directly against the Python implementation so
verification runs with zero external dependencies and catches real code-level
bugs (Stage 4 fault-injection proof).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.escrow import (  # noqa: E402
    STATES,
    TERMINAL_STATES,
    EscrowState,
    arbiter_split,
    fund,
    open_dispute,
    refund,
    release,
)


def check_state_invariants(state: EscrowState, total_supply: int) -> list[str]:
    """Return a list of violated safety invariant names for ``state``."""
    violations: list[str] = []
    if state.status not in STATES:
        violations.append(f"TypeOK(invalid status={state.status!r})")
    if state.buyer_bal < 0 or state.seller_bal < 0 or state.escrow_bal < 0:
        violations.append(
            f"NonNegativeBalances(buyer={state.buyer_bal}, seller={state.seller_bal}, escrow={state.escrow_bal})"
        )
    actual_total = state.buyer_bal + state.seller_bal + state.escrow_bal
    if actual_total != total_supply:
        violations.append(
            f"ConservationOfFunds(expected={total_supply}, actual={actual_total})"
        )
    if state.status in TERMINAL_STATES and state.escrow_bal != 0:
        violations.append(
            f"EscrowZeroWhenSettled(status={state.status}, escrow_bal={state.escrow_bal})"
        )
    return violations


def candidate_actions(state: EscrowState, amounts: tuple[int, ...]) -> list[tuple[str, EscrowState]]:
    """Attempt all actions (including illegal ones) and return accepted transitions."""
    transitions: list[tuple[str, EscrowState]] = []

    for amt in amounts:
        try:
            transitions.append((f"fund({amt})", fund(state, amt)))
        except ValueError:
            pass

    for name, fn in (("release()", release), ("refund()", refund), ("open_dispute()", open_dispute)):
        try:
            transitions.append((name, fn(state)))
        except ValueError:
            pass

    split_shares = sorted({0, state.escrow_bal, state.escrow_bal // 2})
    for share in split_shares:
        try:
            transitions.append((f"arbiter_split({share})", arbiter_split(state, share)))
        except ValueError:
            pass

    return transitions


def explore(initial_buyer: int = 10, initial_seller: int = 0, max_depth: int = 6) -> dict:
    """Run bounded exhaustive BFS over all reachable states and transitions."""
    init = EscrowState.initial(buyer_bal=initial_buyer, seller_bal=initial_seller)
    total_supply = initial_buyer + initial_seller
    amounts = tuple(sorted({1, max(1, initial_buyer // 2), initial_buyer}))

    visited: set[EscrowState] = {init}
    queue: deque[tuple[EscrowState, list[str]]] = deque([(init, [])])
    transitions_checked = 0

    init_violations = check_state_invariants(init, total_supply)
    if init_violations:
        return {
            "ok": False,
            "states_explored": 1,
            "transitions_checked": 0,
            "violations": init_violations,
            "counterexample_trace": [],
            "violating_state": init.__dict__,
        }

    while queue:
        state, trace = queue.popleft()
        if len(trace) >= max_depth:
            continue

        for action_name, next_state in candidate_actions(state, amounts):
            transitions_checked += 1
            next_trace = trace + [action_name]

            # Terminal states must never accept any outgoing transition
            if state.status in TERMINAL_STATES:
                return {
                    "ok": False,
                    "states_explored": len(visited),
                    "transitions_checked": transitions_checked,
                    "violations": [
                        f"TerminalStatesAbsorbing(transition {action_name} accepted from {state.status})"
                    ],
                    "counterexample_trace": next_trace,
                    "violating_state": next_state.__dict__,
                }

            violations = check_state_invariants(next_state, total_supply)
            if violations:
                return {
                    "ok": False,
                    "states_explored": len(visited),
                    "transitions_checked": transitions_checked,
                    "violations": violations,
                    "counterexample_trace": next_trace,
                    "violating_state": next_state.__dict__,
                }

            if next_state not in visited:
                visited.add(next_state)
                queue.append((next_state, next_trace))

    return {
        "ok": True,
        "states_explored": len(visited),
        "transitions_checked": transitions_checked,
        "max_depth": max_depth,
        "invariants": [
            "TypeOK",
            "ConservationOfFunds",
            "NonNegativeBalances",
            "EscrowZeroWhenSettled",
            "TerminalStatesAbsorbing",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Exhaustive BFS invariant checker for escrow.py")
    parser.add_argument("--buyer-bal", type=int, default=10, help="Initial buyer balance (default: 10)")
    parser.add_argument("--max-depth", type=int, default=6, help="Max BFS depth (default: 6)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    result = explore(initial_buyer=args.buyer_bal, max_depth=args.max_depth)
    if args.format == "json":
        print(json.dumps(result, indent=2))
    elif result["ok"]:
        print(
            f"INVARIANTS OK: explored {result['states_explored']} reachable state(s), "
            f"{result['transitions_checked']} transition(s) (depth<={result['max_depth']})."
        )
    else:
        print(
            f"INVARIANT VIOLATION: {', '.join(result['violations'])}\n"
            f"  Counterexample trace: {' -> '.join(result['counterexample_trace'])}\n"
            f"  Violating state:      {result['violating_state']}",
            file=sys.stderr,
        )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
