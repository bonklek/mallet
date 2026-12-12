-------------------------- MODULE LedgerTransfer --------------------------
\* Mallet Stage 2/3/4 TLA+ Starter Template
\*
\* Replace this example (atomic balance transfer between accounts) with your
\* target state machine or concurrency protocol from `spec-plan.md`.
\*
\* Quick run (requires tla2tools.jar / TLC):
\*   java -XX:+UseParallelGC -cp tla2tools.jar tlc2.TLC \
\*     -workers auto -config LedgerTransfer.cfg LedgerTransfer.tla
\*
\* Sample LedgerTransfer.cfg:
\*   SPECIFICATION Spec
\*   CONSTANTS
\*     Accounts = {a1, a2, a3}
\*     InitBalance = 3
\*   INVARIANTS
\*     TypeOK
\*     NonNegativeBalances
\*     ConservationOfValue

EXTENDS Naturals, FiniteSets

CONSTANTS
    Accounts,       \* Set of account identifiers, e.g. {a1, a2, a3}
    InitBalance     \* Initial balance per account (Nat)

VARIABLES
    balance,        \* Function: Accounts -> Nat
    inFlight        \* Pending transfer record or "NONE"

vars == <<balance, inFlight>>

\* Helper: sum of a function f over a finite domain S
RECURSIVE Sum(_, _)
Sum(f, S) ==
    IF S = {} THEN 0
    ELSE LET x == CHOOSE y \in S : TRUE
         IN f[x] + Sum(f, S \ {x})

TotalInitial == InitBalance * Cardinality(Accounts)

-----------------------------------------------------------------------------
\* Initial State & Type Invariant

TypeOK ==
    /\ balance \in [Accounts -> Nat]
    /\ (inFlight = "NONE" \/
        (inFlight.from \in Accounts /\
         inFlight.to \in Accounts /\
         inFlight.amount \in Nat))

Init ==
    /\ balance = [a \in Accounts |-> InitBalance]
    /\ inFlight = "NONE"

-----------------------------------------------------------------------------
\* Transitions (Actions)

\* Begin a transfer by debiting `from` and placing `amount` in flight.
StartTransfer(from, to, amt) ==
    /\ inFlight = "NONE"
    /\ from # to
    /\ amt \in 1..balance[from]
    /\ balance' = [balance EXCEPT ![from] = @ - amt]
    /\ inFlight' = [from |-> from, to |-> to, amount |-> amt]

\* Complete the in-flight transfer by crediting `to`.
CommitTransfer ==
    /\ inFlight # "NONE"
    /\ LET dst == inFlight.to
           amt == inFlight.amount
       IN
       \* MUTATION HOOK (Stage 4 Anti-Vacuity):
       \* To verify ConservationOfValue is non-vacuous, temporarily change
       \* `@ + amt` to `@ + amt + 1` and confirm TLC FAILS with a trace.
       /\ balance' = [balance EXCEPT ![dst] = @ + amt]
       /\ inFlight' = "NONE"

\* Abort the in-flight transfer and refund `from`.
AbortTransfer ==
    /\ inFlight # "NONE"
    /\ LET src == inFlight.from
           amt == inFlight.amount
       IN
       /\ balance' = [balance EXCEPT ![src] = @ + amt]
       /\ inFlight' = "NONE"

Next ==
    \/ \E f, t \in Accounts, amt \in 1..TotalInitial : StartTransfer(f, t, amt)
    \/ CommitTransfer
    \/ AbortTransfer

Spec == Init /\ [][Next]_vars /\ WF_vars(CommitTransfer \/ AbortTransfer)

-----------------------------------------------------------------------------
\* Safety Invariants

NonNegativeBalances ==
    \A a \in Accounts : balance[a] >= 0

InFlightAmount ==
    IF inFlight = "NONE" THEN 0 ELSE inFlight.amount

ConservationOfValue ==
    Sum(balance, Accounts) + InFlightAmount = TotalInitial

\* Liveness (optional — check with PROPERTY EventualSettlement in .cfg)
EventualSettlement ==
    (inFlight # "NONE") ~> (inFlight = "NONE")

=============================================================================
