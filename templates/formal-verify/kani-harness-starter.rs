//! Mallet Stage 2/3/4 Kani Bounded Model Checking Starter Template (Rust)
//!
//! Copy and adapt this module into the target crate (or a dedicated verification
//! module) to prove panic-freedom, overflow-freedom, and critical invariants
//! across all symbolic inputs within bounded unwind depth.
//!
//! Quick run:
//!   cargo kani --harness verify_transfer_conserves_total
//!   cargo kani --harness verify_slice_window_no_panic

/// Example production logic under verification (replace with imports from your crate).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AccountPair {
    pub from: u64,
    pub to: u64,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TransferError {
    InsufficientFunds,
    Overflow,
}

impl AccountPair {
    pub fn transfer(&mut self, amount: u64) -> Result<(), TransferError> {
        let new_from = self
            .from
            .checked_sub(amount)
            .ok_or(TransferError::InsufficientFunds)?;
        let new_to = self
            .to
            .checked_add(amount)
            .ok_or(TransferError::Overflow)?;

        // MUTATION HOOK (Stage 4 Anti-Vacuity):
        // Temporarily replace `self.to = new_to;` with
        // `self.to = new_to.saturating_add(1);` (or skip updating `self.from`)
        // and confirm `cargo kani --harness verify_transfer_conserves_total` FAILS.
        self.from = new_from;
        self.to = new_to;
        Ok(())
    }
}

#[cfg(kani)]
mod verification {
    use super::*;

    /// INV-1 & INV-2: `transfer` never panics, never overflows, and strictly
    /// conserves total balance across both success and error paths.
    #[kani::proof]
    fn verify_transfer_conserves_total() {
        let init_from: u64 = kani::any();
        let init_to: u64 = kani::any();
        let amount: u64 = kani::any();

        // Non-vacuity check: avoid overly tight `kani::assume` that makes the
        // reachable state space empty. Here we allow all u64 pairs whose sum
        // fits in u128 (which is ALL u64 pairs — zero assumptions needed!).
        let initial_total: u128 = (init_from as u128) + (init_to as u128);

        let mut pair = AccountPair {
            from: init_from,
            to: init_to,
        };

        let result = pair.transfer(amount);

        // Conservation must hold regardless of Ok / Err.
        let final_total: u128 = (pair.from as u128) + (pair.to as u128);
        kani::assert(final_total == initial_total, "total balance must be conserved");

        match result {
            Ok(()) => {
                kani::assert(amount <= init_from, "cannot transfer more than available");
                kani::assert(pair.from == init_from - amount, "debit mismatch");
                kani::assert(pair.to == init_to + amount, "credit mismatch");
            }
            Err(TransferError::InsufficientFunds) => {
                kani::assert(amount > init_from, "false InsufficientFunds error");
                kani::assert(pair.from == init_from && pair.to == init_to, "mutated on error");
            }
            Err(TransferError::Overflow) => {
                kani::assert(
                    init_to.checked_add(amount).is_none(),
                    "false Overflow error",
                );
                kani::assert(pair.from == init_from && pair.to == init_to, "mutated on error");
            }
        }
    }

    /// Bounded loop / slice-indexing template showing `#[kani::unwind(N)]`.
    #[kani::proof]
    #[kani::unwind(9)]
    fn verify_slice_window_no_panic() {
        const MAX_LEN: usize = 8;
        let buf: [u8; MAX_LEN] = kani::any();
        let len: usize = kani::any();
        let offset: usize = kani::any();
        let width: usize = kani::any();

        kani::assume(len <= MAX_LEN);
        kani::assume(offset <= len);
        kani::assume(width <= len - offset);

        let window = &buf[offset..offset + width];
        kani::assert(window.len() == width, "window length invariant");
    }
}
