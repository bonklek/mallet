------------------------------ MODULE Escrow ------------------------------
EXTENDS Naturals

CONSTANTS InitialBuyerBal, InitialSellerBal

VARIABLES status, buyer_bal, seller_bal, escrow_bal

vars == <<status, buyer_bal, seller_bal, escrow_bal>>

States == {"INIT", "FUNDED", "DISPUTED", "RELEASED", "REFUNDED"}
TerminalStates == {"RELEASED", "REFUNDED"}
TotalSupply == InitialBuyerBal + InitialSellerBal

Init ==
    /\ status = "INIT"
    /\ buyer_bal = InitialBuyerBal
    /\ seller_bal = InitialSellerBal
    /\ escrow_bal = 0

Fund(amt) ==
    /\ status = "INIT"
    /\ amt \in 1..buyer_bal
    /\ status' = "FUNDED"
    /\ buyer_bal' = buyer_bal - amt
    /\ seller_bal' = seller_bal
    /\ escrow_bal' = escrow_bal + amt

Release ==
    /\ status \in {"FUNDED", "DISPUTED"}
    /\ status' = "RELEASED"
    /\ buyer_bal' = buyer_bal
    /\ seller_bal' = seller_bal + escrow_bal
    /\ escrow_bal' = 0

Refund ==
    /\ status \in {"FUNDED", "DISPUTED"}
    /\ status' = "REFUNDED"
    /\ buyer_bal' = buyer_bal + escrow_bal
    /\ seller_bal' = seller_bal
    /\ escrow_bal' = 0

OpenDispute ==
    /\ status = "FUNDED"
    /\ status' = "DISPUTED"
    /\ UNCHANGED <<buyer_bal, seller_bal, escrow_bal>>

ArbiterSplit(seller_share) ==
    /\ status = "DISPUTED"
    /\ seller_share \in 0..escrow_bal
    /\ status' = IF seller_share > 0 THEN "RELEASED" ELSE "REFUNDED"
    /\ buyer_bal' = buyer_bal + (escrow_bal - seller_share)
    /\ seller_bal' = seller_bal + seller_share
    /\ escrow_bal' = 0

Next ==
    \/ \E amt \in 1..buyer_bal : Fund(amt)
    \/ Release
    \/ Refund
    \/ OpenDispute
    \/ \E s \in 0..escrow_bal : ArbiterSplit(s)

Spec == Init /\ [][Next]_vars

\* ---- Safety Invariants ----

TypeOK ==
    /\ status \in States
    /\ buyer_bal \in Nat
    /\ seller_bal \in Nat
    /\ escrow_bal \in Nat

ConservationOfFunds ==
    buyer_bal + seller_bal + escrow_bal = TotalSupply

NonNegativeBalances ==
    /\ buyer_bal >= 0
    /\ seller_bal >= 0
    /\ escrow_bal >= 0

EscrowZeroWhenSettled ==
    status \in TerminalStates => escrow_bal = 0

\* MUTATION HOOK (Stage 4): Removing `escrow_bal' = 0` in Release or allowing
\* Refund from TerminalStates must violate ConservationOfFunds or
\* EscrowZeroWhenSettled and produce a counterexample trace.
===========================================================================
