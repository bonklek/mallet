"""Two-party escrow state machine with strict conservation of funds.

States:
  INIT      -> buyer can fund escrow (transitions to FUNDED)
  FUNDED    -> buyer can release to seller (RELEASED),
               seller can refund buyer (REFUNDED), or
               either party can open a dispute (DISPUTED)
  DISPUTED  -> arbiter can split/resolve to RELEASED or REFUNDED
  RELEASED  -> terminal state (escrow_bal == 0)
  REFUNDED  -> terminal state (escrow_bal == 0)
"""

from __future__ import annotations

from dataclasses import dataclass

STATES = ("INIT", "FUNDED", "DISPUTED", "RELEASED", "REFUNDED")
TERMINAL_STATES = frozenset({"RELEASED", "REFUNDED"})


@dataclass(frozen=True)
class EscrowState:
    status: str
    buyer_bal: int
    seller_bal: int
    escrow_bal: int

    @classmethod
    def initial(cls, buyer_bal: int = 100, seller_bal: int = 0) -> "EscrowState":
        if buyer_bal < 0 or seller_bal < 0:
            raise ValueError("Initial balances must be non-negative")
        return cls(
            status="INIT",
            buyer_bal=buyer_bal,
            seller_bal=seller_bal,
            escrow_bal=0,
        )


def fund(state: EscrowState, amount: int) -> EscrowState:
    """Buyer deposits ``amount`` into escrow from ``INIT``."""
    if state.status != "INIT":
        raise ValueError(f"Cannot fund in state {state.status}")
    if amount <= 0 or amount > state.buyer_bal:
        raise ValueError(f"Invalid fund amount {amount} for buyer_bal={state.buyer_bal}")
    return EscrowState(
        status="FUNDED",
        buyer_bal=state.buyer_bal - amount,
        seller_bal=state.seller_bal,
        escrow_bal=state.escrow_bal + amount,
    )


def release(state: EscrowState) -> EscrowState:
    """Release escrowed funds to the seller from ``FUNDED`` or ``DISPUTED``."""
    if state.status not in ("FUNDED", "DISPUTED"):
        raise ValueError(f"Cannot release in state {state.status}")
    payout = state.escrow_bal
    return EscrowState(
        status="RELEASED",
        buyer_bal=state.buyer_bal,
        seller_bal=state.seller_bal + payout,
        escrow_bal=0,
    )


def refund(state: EscrowState) -> EscrowState:
    """Refund escrowed funds back to the buyer from ``FUNDED`` or ``DISPUTED``."""
    if state.status not in ("FUNDED", "DISPUTED"):
        raise ValueError(f"Cannot refund in state {state.status}")
    payout = state.escrow_bal
    return EscrowState(
        status="REFUNDED",
        buyer_bal=state.buyer_bal + payout,
        seller_bal=state.seller_bal,
        escrow_bal=0,
    )


def open_dispute(state: EscrowState) -> EscrowState:
    """Escalate a ``FUNDED`` escrow to ``DISPUTED`` for arbitration."""
    if state.status != "FUNDED":
        raise ValueError(f"Cannot open dispute in state {state.status}")
    return EscrowState(
        status="DISPUTED",
        buyer_bal=state.buyer_bal,
        seller_bal=state.seller_bal,
        escrow_bal=state.escrow_bal,
    )


def arbiter_split(state: EscrowState, seller_share: int) -> EscrowState:
    """Arbiter resolves a ``DISPUTED`` escrow by splitting funds between seller and buyer."""
    if state.status != "DISPUTED":
        raise ValueError(f"Cannot split in state {state.status}")
    if seller_share < 0 or seller_share > state.escrow_bal:
        raise ValueError(f"Invalid seller_share {seller_share} for escrow_bal={state.escrow_bal}")
    buyer_share = state.escrow_bal - seller_share
    return EscrowState(
        status="RELEASED" if seller_share > 0 else "REFUNDED",
        buyer_bal=state.buyer_bal + buyer_share,
        seller_bal=state.seller_bal + seller_share,
        escrow_bal=0,
    )
