//! Mallet Stage 2/3/4 Verus Starter Template (Unbounded Rust Verification)
//!
//! Verus verifies unbounded functional correctness of Rust code using SMT
//! (Z3) with zero runtime overhead for `spec` and `proof` annotations.
//!
//! Quick run:
//!   verus verus-starter.rs
//!   # or inside a Verus-enabled Cargo workspace:
//!   cargo verus verify

use vstd::prelude::*;

verus! {

/// Ghost specification: sum of a sequence of u64 values as unbounded `int`.
pub open spec fn spec_sum(s: Seq<u64>) -> int
    decreases s.len(),
{
    if s.len() == 0 {
        0
    } else {
        spec_sum(s.drop_last()) + s.last() as int
    }
}

/// Checked balance transfer with unbounded conservation postcondition.
pub fn checked_transfer(from: u64, to: u64, amount: u64) -> (res: Option<(u64, u64)>)
    ensures
        match res {
            Some((new_from, new_to)) => {
                amount <= from
                    && to + amount <= u64::MAX
                    && new_from == from - amount
                    && new_to == to + amount
                    && (new_from as int) + (new_to as int) == (from as int) + (to as int)
            }
            None => amount > from || to + amount > u64::MAX,
        },
{
    if amount > from {
        return None;
    }
    if amount > u64::MAX - to {
        return None;
    }
    let new_from = from - amount;
    // MUTATION HOOK (Stage 4 Anti-Vacuity — code-level fault injection):
    // Temporarily change `to + amount` to `to + amount - 1` (or swap operands)
    // and confirm `verus verus-starter.rs` FAILS on the conservation postcondition.
    let new_to = to + amount;
    Some((new_from, new_to))
}

/// Verified loop with explicit loop invariant and `decreases` termination metric.
/// Computes the exact sum of `xs` in `u128` without overflow.
pub fn sum_u64_slice(xs: &[u64]) -> (total: u128)
    requires
        xs@.len() <= 1_000_000,
    ensures
        total as int == spec_sum(xs@),
{
    let mut acc: u128 = 0;
    let mut i: usize = 0;

    while i < xs.len()
        invariant
            0 <= i <= xs@.len(),
            xs@.len() <= 1_000_000,
            acc as int == spec_sum(xs@.take(i as int)),
            acc <= (i as u128) * (u64::MAX as u128),
        decreases xs@.len() - i,
    {
        proof {
            assert(xs@.take((i + 1) as int).drop_last() =~= xs@.take(i as int));
            assert(xs@.take((i + 1) as int).last() == xs@[i as int]);
        }
        acc = acc + (xs[i] as u128);
        i = i + 1;
    }

    proof {
        assert(xs@.take(xs@.len() as int) =~= xs@);
    }
    acc
}

} // verus!

fn main() {}
