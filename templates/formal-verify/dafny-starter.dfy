// Mallet Stage 2/3/4 Dafny Starter Template (Imperative Contracts & Loops)
//
// Proves pre/postconditions, conservation invariants, and loop termination
// (`decreases`) across unbounded inputs.
//
// Quick run:
//   dafny verify dafny-starter.dfy

module MalletDafnyStarter {

  // Ghost specification: mathematical sum of a sequence of integers.
  ghost function SeqSum(s: seq<int>): int
    decreases |s|
  {
    if |s| == 0 then 0 else SeqSum(s[..|s|-1]) + s[|s|-1]
  }

  // Method contract: non-negative transfer preserving total balance.
  method Transfer(fromBal: nat, toBal: nat, amount: nat)
      returns (ok: bool, newFrom: nat, newTo: nat)
    ensures ok <==> amount <= fromBal
    ensures ok ==> newFrom == fromBal - amount && newTo == toBal + amount
    ensures !ok ==> newFrom == fromBal && newTo == toBal
    ensures newFrom + newTo == fromBal + toBal
  {
    if amount > fromBal {
      return false, fromBal, toBal;
    }
    newFrom := fromBal - amount;
    // MUTATION HOOK (Stage 4 Anti-Vacuity — code-level fault injection):
    // Temporarily change `toBal + amount` to `toBal + amount + 1` and confirm
    // `dafny verify dafny-starter.dfy` FAILS on `newFrom + newTo == fromBal + toBal`.
    newTo := toBal + amount;
    ok := true;
  }

  // Verified loop with explicit invariant and `decreases` termination measure.
  method SumArray(a: array<int>) returns (total: int)
    ensures total == SeqSum(a[..])
  {
    total := 0;
    var i: int := 0;
    while i < a.Length
      invariant 0 <= i <= a.Length
      invariant total == SeqSum(a[..i])
      decreases a.Length - i
    {
      assert a[..i+1][..i] == a[..i];
      total := total + a[i];
      i := i + 1;
    }
    assert a[..a.Length] == a[..];
  }

  // Binary search with sortedness precondition and termination proof.
  predicate Sorted(a: seq<int>)
  {
    forall i, j :: 0 <= i < j < |a| ==> a[i] <= a[j]
  }

  method BinarySearch(a: array<int>, key: int) returns (idx: int)
    requires Sorted(a[..])
    ensures 0 <= idx < a.Length ==> a[idx] == key
    ensures idx < 0 ==> forall k :: 0 <= k < a.Length ==> a[k] != key
  {
    var lo := 0;
    var hi := a.Length;
    while lo < hi
      invariant 0 <= lo <= hi <= a.Length
      invariant forall k :: 0 <= k < lo ==> a[k] < key
      invariant forall k :: hi <= k < a.Length ==> a[k] > key
      decreases hi - lo
    {
      var mid := lo + (hi - lo) / 2;
      if a[mid] < key {
        lo := mid + 1;
      } else if a[mid] > key {
        hi := mid;
      } else {
        return mid;
      }
    }
    return -1;
  }
}
