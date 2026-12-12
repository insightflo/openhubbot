module
prelude
public import Expected
import Init.Data.Nat.Basic
import Init.Data.BitVec.BasicAux
import Anneal.InitLemmas
import Anneal.MirWp
import Anneal.MirSymExec
import Anneal.PureLift.BvLin

namespace Proof

open Trusted.MirAst Trusted.MirSemantics Anneal.MirWp Anneal.MirSymExec
open Anneal.MirTotal Anneal.PureLift.BvLin

/-! ## Scalar, Arithmetic, and Contract-Discharge Helpers -/

private def U64_MOD : Nat := Nat.pow 2 64

private def u64Val (n : Nat) : Val :=
  .scalar ⟨.i64, false, BitVec.ofNat 128 n⟩

private theorem pow64_lt_pow128 : U64_MOD < Nat.pow 2 128 := by decide
private theorem bool_false_or (b : Bool) : (false || b) = b := rfl

private theorem nat_le_of_not_lt {a b : Nat} (h : ¬ (a < b)) : b ≤ a := by
  cases Nat.lt_or_ge a b with
  | inl hlt => exact False.elim (h hlt)
  | inr hge => exact hge

private theorem nat_lt_of_not_le {a b : Nat} (h : ¬ (a ≤ b)) : b < a := by
  cases Nat.lt_or_ge b a with
  | inl hlt => exact hlt
  | inr hge => exact False.elim (h hge)

private theorem nat_ge_one_of_ne_zero {n : Nat} (h : n ≠ 0) : 1 ≤ n := by
  cases n with
  | zero => exact False.elim (h rfl)
  | succ m => exact Nat.succ_le_succ (Nat.zero_le m)

private theorem nat_lt_u64_toNat (n : Nat) (hn : n < U64_MOD) :
    (BitVec.ofNat 128 n).toNat < intWidthModulus .i64 := by
  rw [bv_toNat_ofNat]
  exact Nat.lt_of_le_of_lt (Nat.mod_le _ _) hn

private theorem u64_ofNat_toNat (n : Nat) (hn : n < U64_MOD) :
    (BitVec.ofNat 128 n).toNat = n := by
  rw [bv_toNat_ofNat]
  exact Anneal.InitLemmas.nat_mod_eq_of_lt (Nat.lt_trans hn pow64_lt_pow128)

private theorem truncateBitsComp_u64_of_lt (n : Nat) (hn : n < U64_MOD) :
    truncateBitsComp .i64 (BitVec.ofNat 128 n) = BitVec.ofNat 128 n := by
  rw [truncateBitsComp_eq]
  exact truncateBits_of_toNat_lt (nat_lt_u64_toNat n hn)

private theorem decodeScalar_u64 (n : Nat) (hn : n < U64_MOD) :
    decodeScalar ⟨.i64, false, BitVec.ofNat 128 n⟩ = Int.ofNat n := by
  rw [decodeScalar_unsigned_of_lt (nat_lt_u64_toNat n hn), u64_ofNat_toNat n hn]

private theorem u64_of_checkVal {v : Val} (h : checkVal v (.int .i64 false) = true) :
    ∃ n : Nat, n < U64_MOD ∧ v = u64Val n := by
  let ⟨bits, hv, hTrunc⟩ := checkVal_int_iff.mp h
  refine ⟨bits.toNat, ?_, ?_⟩
  · have hEq : (truncateBits .i64 bits).toNat = bits.toNat := congrArg BitVec.toNat hTrunc
    rw [toNat_truncateBits] at hEq
    rw [← hEq]
    exact Nat.mod_lt _ (by decide)
  · rw [hv]
    dsimp only [u64Val]
    rw [bv_ofNat_toNat]

private theorem totalNormal_of_executes {p : Program} {defId : DefId}
    {body : Body} {args : List Val} {retVal : Val}
    (hBody : Trusted.MirSemantics.getElem? p.bodies defId = some body)
    (hAdm : BodyStaticAdmitted p body = true)
    (hValid : ValidEntryArgs body args)
    (hExec :
      Executes body
        (mkState 0 0 (initLocalsLoop body args 0 body.locals)) retVal)
    (hNoCall : bodyHasAnyCall body = false := by rfl) :
    WellFormed (entryProgForBody p defId) { args := args } ∧
    (¬ Diverges (entryProgForBody p defId) { args := args }) ∧
    (∀ out : TerminalOut,
      Behavior (entryProgForBody p defId) { args := args } out →
      out = .returned ⟨retVal, ⟨[]⟩⟩) := by
  let ⟨fuel, hRuns⟩ := executes_iff_wpState.mp hExec
  have hExecEntry :
      execProg (entryProgForBody p defId) fuel { args := args }
        (fun out => out = .returned ⟨retVal, ⟨[]⟩⟩) := by
    unfold execProg
    rw [initState_entryProgForBody hBody hAdm hValid]
    exact execOutcomeState_entryProg_of_noFault hBody
      (isSingleFrame0_mkState 0 0 _) hRuns hNoCall
  have ⟨hSat, hNDiv, _, _, _⟩ :=
    wellFormed_and_spec_of_wp (entryProgForBody p defId) { args := args } fuel
      (fun out => out = .returned ⟨retVal, ⟨[]⟩⟩)
      (wpProg_of_execProg hExecEntry)
  exact ⟨hSat.1, hNDiv, hSat.2⟩

/-! ## Symbolic Execution Path-Check Helpers -/

private noncomputable def env1 (v0 : Val) : SymEnv := fun _ => v0

private theorem listAll_sound {α : Type} {xs : List α} {f : α → Bool} {x : α}
    (hAll : xs.all f = true) (hMem : x ∈ xs) : f x = true := by
  induction xs with
  | nil => cases hMem
  | cons hd tl ih =>
    dsimp only [List.all] at hAll
    cases hMem with
    | head _ => exact Anneal.InitLemmas.bool_and_left hAll
    | tail _ hT => exact ih (Anneal.InitLemmas.bool_and_right hAll) hT

private noncomputable def checkPaths (body : Body) (fuel : Nat)
    (argsTemplate : List SymVal) (pred : SymBool × SymVal → Bool) : Bool :=
  match symRunPaths body fuel (.lit true) (symEntry body argsTemplate) with
  | some paths => paths.all pred
  | none => false

private theorem runPaths_check_sound {body : Body} {fuel : Nat}
    {argsTemplate : List SymVal} {pred : SymBool × SymVal → Bool}
    (hChk : checkPaths body fuel argsTemplate pred = true)
    (env : SymEnv) :
    ∃ lf : SymBool × SymVal,
      pred lf = true ∧
      lf.1.eval env = true ∧
      Executes body (mkState 0 0 (initLocalsLoop body
        (argsTemplate.map (SymVal.eval env)) 0 body.locals)) (lf.2.eval env) := by
  unfold checkPaths at hChk
  cases hRun : symRunPaths body fuel (.lit true) (symEntry body argsTemplate) with
  | none => rw [hRun] at hChk; cases hChk
  | some paths =>
    rw [hRun] at hChk
    let ⟨lf, hMem, hEv, hExec⟩ := symRunPaths_sound rfl hRun env rfl
    rw [symEntry_toState] at hExec
    exact ⟨lf, listAll_sound hChk hMem, hEv, hExec⟩

private noncomputable def hasAtom (pc : SymBool) (p : SymBool → Bool) : Bool :=
  if p pc then true
  else match pc with
    | .bin .bitAnd l r => hasAtom l p || hasAtom r p
    | _ => false

private theorem hasAtom_sound {pc : SymBool} {p : SymBool → Bool} {env : SymEnv}
    (hHas : hasAtom pc p = true) (hEv : pc.eval env = true) :
    ∃ a : SymBool, p a = true ∧ a.eval env = true := by
  induction pc with
  | lit b =>
    unfold hasAtom at hHas
    cases hp : p (.lit b) with
    | true => exact ⟨.lit b, hp, hEv⟩
    | false => rw [hp] at hHas; cases hHas
  | var id =>
    unfold hasAtom at hHas
    cases hp : p (.var id) with
    | true => exact ⟨.var id, hp, hEv⟩
    | false => rw [hp] at hHas; cases hHas
  | not a _ =>
    unfold hasAtom at hHas
    cases hp : p (.not a) with
    | true => exact ⟨.not a, hp, hEv⟩
    | false => rw [hp] at hHas; cases hHas
  | cmp op l r =>
    unfold hasAtom at hHas
    cases hp : p (.cmp op l r) with
    | true => exact ⟨.cmp op l r, hp, hEv⟩
    | false => rw [hp] at hHas; cases hHas
  | bin op l r ihl ihr =>
    unfold hasAtom at hHas
    cases hp : p (.bin op l r) with
    | true => exact ⟨.bin op l r, hp, hEv⟩
    | false =>
      rw [hp] at hHas
      cases op with
      | bitAnd =>
        change (hasAtom l p || hasAtom r p) = true at hHas
        dsimp only [SymBool.eval] at hEv
        rw [evalBinOpComp_eq] at hEv
        change (l.eval env && r.eval env) = true at hEv
        have hL := Anneal.InitLemmas.bool_and_left hEv
        have hR := Anneal.InitLemmas.bool_and_right hEv
        cases hl : hasAtom l p with
        | true => exact ihl hl hL
        | false =>
          rw [hl, bool_false_or] at hHas
          exact ihr hHas hR
      | _ => cases hHas

/-! ## Symbolic `u64` & `bool` Evaluators and Matchers -/

private theorem int_ofNat_beq_true_iff (a b : Nat) :
    (Int.ofNat a == Int.ofNat b) = true ↔ a = b := by
  constructor
  · intro h
    exact Int.ofNat.inj (int_beq_iff_eq.mp h)
  · intro h
    subst h
    exact int_beq_self_eq_true (Int.ofNat a)

private theorem int_ofNat_beq_false_iff (a b : Nat) :
    (Int.ofNat a == Int.ofNat b) = false ↔ a ≠ b := by
  constructor
  · intro h hEq
    have hT := (int_ofNat_beq_true_iff a b).mpr hEq
    rw [hT] at h; cases h
  · intro hNe
    cases hb : (Int.ofNat a == Int.ofNat b) with
    | false => rfl
    | true => exact False.elim (hNe ((int_ofNat_beq_true_iff a b).mp hb))

private theorem eval_var_u64 {env : SymEnv} {idx n : Nat}
    (hn : n < U64_MOD) (hEnv : env idx = u64Val n) :
    (SymScalar.var idx .i64 false).eval env = ⟨.i64, false, BitVec.ofNat 128 n⟩ := by
  dsimp only [SymScalar.eval]
  rw [hEnv]
  dsimp only [u64Val]
  rw [truncateBitsComp_u64_of_lt n hn]

private theorem eval_lit_u64 (env : SymEnv) (bits : BitVec 128) (k : Nat)
    (hk : k < U64_MOD) (hBits : bits.toNat = k) :
    (SymScalar.lit ⟨.i64, false, bits⟩).eval env = ⟨.i64, false, BitVec.ofNat 128 k⟩ := by
  have hBv : bits = BitVec.ofNat 128 k := by
    rw [← hBits]; exact (bv_ofNat_toNat bits).symm
  dsimp only [SymScalar.eval]
  rw [hBv, truncateBitsComp_u64_of_lt k hk]

private theorem eval_cmp_u64_lt {env : SymEnv} {idx n k : Nat} {bits : BitVec 128}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n) (hBits : bits.toNat = k) :
    (SymBool.cmp .lt (.var idx .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env =
      decide (n < k) := by
  dsimp only [SymBool.eval]
  rw [eval_var_u64 hn hEnv, eval_lit_u64 env bits k hk hBits, evalBinOpComp_eq]
  rw [(evalBinOp_cmp_eq .i64 false (BitVec.ofNat 128 n) (BitVec.ofNat 128 k)).2.2.1]
  dsimp only
  rw [decodeScalar_u64 n hn, decodeScalar_u64 k hk]
  cases Nat.lt_or_ge n k with
  | inl h =>
    rw [decide_eq_true h, decide_eq_true ((Anneal.InitLemmas.int_ofNat_lt_iff n k).mpr h)]
  | inr h =>
    have hNot : ¬ (n < k) := Nat.not_lt_of_ge h
    rw [decide_eq_false hNot,
        decide_eq_false (fun hi => hNot ((Anneal.InitLemmas.int_ofNat_lt_iff n k).mp hi))]

private theorem eval_cmp_u64_le {env : SymEnv} {idx n k : Nat} {bits : BitVec 128}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n) (hBits : bits.toNat = k) :
    (SymBool.cmp .le (.var idx .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env =
      decide (n ≤ k) := by
  dsimp only [SymBool.eval]
  rw [eval_var_u64 hn hEnv, eval_lit_u64 env bits k hk hBits, evalBinOpComp_eq]
  rw [(evalBinOp_cmp_eq .i64 false (BitVec.ofNat 128 n) (BitVec.ofNat 128 k)).2.2.2.1]
  dsimp only
  rw [decodeScalar_u64 n hn, decodeScalar_u64 k hk]
  cases Nat.lt_or_ge k n with
  | inr h =>
    rw [decide_eq_true h, decide_eq_true ((Anneal.InitLemmas.int_ofNat_le_iff n k).mpr h)]
  | inl h =>
    have hNot : ¬ (n ≤ k) := Nat.not_le_of_gt h
    rw [decide_eq_false hNot,
        decide_eq_false (fun hi => hNot ((Anneal.InitLemmas.int_ofNat_le_iff n k).mp hi))]

private theorem eval_cmp_u64_gt {env : SymEnv} {idx n k : Nat} {bits : BitVec 128}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n) (hBits : bits.toNat = k) :
    (SymBool.cmp .gt (.var idx .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env =
      decide (k < n) := by
  dsimp only [SymBool.eval]
  rw [eval_var_u64 hn hEnv, eval_lit_u64 env bits k hk hBits, evalBinOpComp_eq]
  rw [(evalBinOp_cmp_eq .i64 false (BitVec.ofNat 128 n) (BitVec.ofNat 128 k)).2.2.2.2.1]
  dsimp only
  rw [decodeScalar_u64 n hn, decodeScalar_u64 k hk]
  cases Nat.lt_or_ge k n with
  | inl h =>
    rw [decide_eq_true h, decide_eq_true ((Anneal.InitLemmas.int_ofNat_lt_iff k n).mpr h)]
  | inr h =>
    have hNot : ¬ (k < n) := Nat.not_lt_of_ge h
    rw [decide_eq_false hNot,
        decide_eq_false (fun hi => hNot ((Anneal.InitLemmas.int_ofNat_lt_iff k n).mp hi))]

private theorem eval_cmp_u64_ge {env : SymEnv} {idx n k : Nat} {bits : BitVec 128}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n) (hBits : bits.toNat = k) :
    (SymBool.cmp .ge (.var idx .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env =
      decide (k ≤ n) := by
  dsimp only [SymBool.eval]
  rw [eval_var_u64 hn hEnv, eval_lit_u64 env bits k hk hBits, evalBinOpComp_eq]
  rw [(evalBinOp_cmp_eq .i64 false (BitVec.ofNat 128 n) (BitVec.ofNat 128 k)).2.2.2.2.2]
  dsimp only
  rw [decodeScalar_u64 n hn, decodeScalar_u64 k hk]
  cases Nat.lt_or_ge n k with
  | inr h =>
    rw [decide_eq_true h, decide_eq_true ((Anneal.InitLemmas.int_ofNat_le_iff k n).mpr h)]
  | inl h =>
    have hNot : ¬ (k ≤ n) := Nat.not_le_of_gt h
    rw [decide_eq_false hNot,
        decide_eq_false (fun hi => hNot ((Anneal.InitLemmas.int_ofNat_le_iff k n).mp hi))]

private theorem eval_cmp_u64_eq {env : SymEnv} {idx n k : Nat} {bits : BitVec 128}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n) (hBits : bits.toNat = k) :
    (SymBool.cmp .eq (.var idx .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env =
      (Int.ofNat n == Int.ofNat k) := by
  dsimp only [SymBool.eval]
  rw [eval_var_u64 hn hEnv, eval_lit_u64 env bits k hk hBits, evalBinOpComp_eq]
  rw [(evalBinOp_cmp_eq .i64 false (BitVec.ofNat 128 n) (BitVec.ofNat 128 k)).1]
  dsimp only
  rw [decodeScalar_u64 n hn, decodeScalar_u64 k hk]

private theorem eval_cmp_u64_ne {env : SymEnv} {idx n k : Nat} {bits : BitVec 128}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n) (hBits : bits.toNat = k) :
    (SymBool.cmp .ne (.var idx .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env =
      !(Int.ofNat n == Int.ofNat k) := by
  dsimp only [SymBool.eval]
  rw [eval_var_u64 hn hEnv, eval_lit_u64 env bits k hk hBits, evalBinOpComp_eq]
  rw [(evalBinOp_cmp_eq .i64 false (BitVec.ofNat 128 n) (BitVec.ofNat 128 k)).2.1]
  dsimp only
  rw [decodeScalar_u64 n hn, decodeScalar_u64 k hk]
  rfl

-- Path-condition atom matchers
private noncomputable def atomEqU64 (idx k : Nat) : SymBool → Bool
  | .cmp .eq (.var i .i64 false) (.lit ⟨.i64, false, bits⟩) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .not (.cmp .ne (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private noncomputable def atomNotEqU64 (idx k : Nat) : SymBool → Bool
  | .not (.cmp .eq (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .cmp .ne (.var i .i64 false) (.lit ⟨.i64, false, bits⟩) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private noncomputable def atomGtU64 (idx k : Nat) : SymBool → Bool
  | .cmp .gt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .not (.cmp .le (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private noncomputable def atomNotGtU64 (idx k : Nat) : SymBool → Bool
  | .not (.cmp .gt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .cmp .le (.var i .i64 false) (.lit ⟨.i64, false, bits⟩) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private noncomputable def atomGeU64 (idx k : Nat) : SymBool → Bool
  | .cmp .ge (.var i .i64 false) (.lit ⟨.i64, false, bits⟩) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .not (.cmp .lt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private noncomputable def atomNotGeU64 (idx k : Nat) : SymBool → Bool
  | .not (.cmp .ge (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .cmp .lt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private theorem hasAtom_eqU64 {pc : SymBool} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n)
    (hHas : hasAtom pc (atomEqU64 idx k) = true) (hEv : pc.eval env = true) :
    n = k := by
  let ⟨a, ha, haEv⟩ := hasAtom_sound hHas hEv
  cases a with
  | cmp op l r =>
    cases op <;> try cases ha
    cases l with
    | var i w s =>
      cases w <;> try cases ha
      cases s <;> try cases ha
      cases r with
      | lit sv =>
        cases sv with
        | mk rw rs bits =>
          cases rw <;> try cases ha
          cases rs <;> try cases ha
          dsimp only [atomEqU64] at ha
          have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
          have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
          subst hi
          rw [eval_cmp_u64_eq hn hk hEnv hb] at haEv
          exact (int_ofNat_beq_true_iff n k).mp haEv
      | _ => cases ha
    | _ => cases ha
  | not inner =>
    cases inner with
    | cmp op l r =>
      cases op <;> try cases ha
      cases l with
      | var i w s =>
        cases w <;> try cases ha
        cases s <;> try cases ha
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases ha
            cases rs <;> try cases ha
            dsimp only [atomEqU64] at ha
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
            subst hi
            change !((SymBool.cmp .ne (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env) = true at haEv
            have hF := Anneal.InitLemmas.bool_not_true_eq_false haEv
            rw [eval_cmp_u64_ne hn hk hEnv hb] at hF
            cases hEqB : (Int.ofNat n == Int.ofNat k) with
            | true => exact (int_ofNat_beq_true_iff n k).mp hEqB
            | false => rw [hEqB] at hF; cases hF
        | _ => cases ha
      | _ => cases ha
    | _ => cases ha
  | _ => cases ha

private theorem hasAtom_notEqU64 {pc : SymBool} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n)
    (hHas : hasAtom pc (atomNotEqU64 idx k) = true) (hEv : pc.eval env = true) :
    n ≠ k := by
  let ⟨a, ha, haEv⟩ := hasAtom_sound hHas hEv
  cases a with
  | not inner =>
    cases inner with
    | cmp op l r =>
      cases op <;> try cases ha
      cases l with
      | var i w s =>
        cases w <;> try cases ha
        cases s <;> try cases ha
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases ha
            cases rs <;> try cases ha
            dsimp only [atomNotEqU64] at ha
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
            subst hi
            change !((SymBool.cmp .eq (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env) = true at haEv
            have hF := Anneal.InitLemmas.bool_not_true_eq_false haEv
            rw [eval_cmp_u64_eq hn hk hEnv hb] at hF
            exact (int_ofNat_beq_false_iff n k).mp hF
        | _ => cases ha
      | _ => cases ha
    | _ => cases ha
  | cmp op l r =>
    cases op <;> try cases ha
    cases l with
    | var i w s =>
      cases w <;> try cases ha
      cases s <;> try cases ha
      cases r with
      | lit sv =>
        cases sv with
        | mk rw rs bits =>
          cases rw <;> try cases ha
          cases rs <;> try cases ha
          dsimp only [atomNotEqU64] at ha
          have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
          have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
          subst hi
          rw [eval_cmp_u64_ne hn hk hEnv hb] at haEv
          exact (int_ofNat_beq_false_iff n k).mp (Anneal.InitLemmas.bool_not_true_eq_false haEv)
      | _ => cases ha
    | _ => cases ha
  | _ => cases ha

private theorem hasAtom_gtU64 {pc : SymBool} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n)
    (hHas : hasAtom pc (atomGtU64 idx k) = true) (hEv : pc.eval env = true) :
    k < n := by
  let ⟨a, ha, haEv⟩ := hasAtom_sound hHas hEv
  cases a with
  | cmp op l r =>
    cases op <;> try cases ha
    cases l with
    | var i w s =>
      cases w <;> try cases ha
      cases s <;> try cases ha
      cases r with
      | lit sv =>
        cases sv with
        | mk rw rs bits =>
          cases rw <;> try cases ha
          cases rs <;> try cases ha
          dsimp only [atomGtU64] at ha
          have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
          have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
          subst hi
          rw [eval_cmp_u64_gt hn hk hEnv hb] at haEv
          exact of_decide_eq_true haEv
      | _ => cases ha
    | _ => cases ha
  | not inner =>
    cases inner with
    | cmp op l r =>
      cases op <;> try cases ha
      cases l with
      | var i w s =>
        cases w <;> try cases ha
        cases s <;> try cases ha
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases ha
            cases rs <;> try cases ha
            dsimp only [atomGtU64] at ha
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
            subst hi
            change !((SymBool.cmp .le (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env) = true at haEv
            have hF := Anneal.InitLemmas.bool_not_true_eq_false haEv
            rw [eval_cmp_u64_le hn hk hEnv hb] at hF
            exact nat_lt_of_not_le (of_decide_eq_false hF)
        | _ => cases ha
      | _ => cases ha
    | _ => cases ha
  | _ => cases ha

private theorem hasAtom_notGtU64 {pc : SymBool} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n)
    (hHas : hasAtom pc (atomNotGtU64 idx k) = true) (hEv : pc.eval env = true) :
    n ≤ k := by
  let ⟨a, ha, haEv⟩ := hasAtom_sound hHas hEv
  cases a with
  | not inner =>
    cases inner with
    | cmp op l r =>
      cases op <;> try cases ha
      cases l with
      | var i w s =>
        cases w <;> try cases ha
        cases s <;> try cases ha
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases ha
            cases rs <;> try cases ha
            dsimp only [atomNotGtU64] at ha
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
            subst hi
            change !((SymBool.cmp .gt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env) = true at haEv
            have hF := Anneal.InitLemmas.bool_not_true_eq_false haEv
            rw [eval_cmp_u64_gt hn hk hEnv hb] at hF
            exact nat_le_of_not_lt (of_decide_eq_false hF)
        | _ => cases ha
      | _ => cases ha
    | _ => cases ha
  | cmp op l r =>
    cases op <;> try cases ha
    cases l with
    | var i w s =>
      cases w <;> try cases ha
      cases s <;> try cases ha
      cases r with
      | lit sv =>
        cases sv with
        | mk rw rs bits =>
          cases rw <;> try cases ha
          cases rs <;> try cases ha
          dsimp only [atomNotGtU64] at ha
          have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
          have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
          subst hi
          rw [eval_cmp_u64_le hn hk hEnv hb] at haEv
          exact of_decide_eq_true haEv
      | _ => cases ha
    | _ => cases ha
  | _ => cases ha

private theorem hasAtom_geU64 {pc : SymBool} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n)
    (hHas : hasAtom pc (atomGeU64 idx k) = true) (hEv : pc.eval env = true) :
    k ≤ n := by
  let ⟨a, ha, haEv⟩ := hasAtom_sound hHas hEv
  cases a with
  | cmp op l r =>
    cases op <;> try cases ha
    cases l with
    | var i w s =>
      cases w <;> try cases ha
      cases s <;> try cases ha
      cases r with
      | lit sv =>
        cases sv with
        | mk rw rs bits =>
          cases rw <;> try cases ha
          cases rs <;> try cases ha
          dsimp only [atomGeU64] at ha
          have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
          have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
          subst hi
          rw [eval_cmp_u64_ge hn hk hEnv hb] at haEv
          exact of_decide_eq_true haEv
      | _ => cases ha
    | _ => cases ha
  | not inner =>
    cases inner with
    | cmp op l r =>
      cases op <;> try cases ha
      cases l with
      | var i w s =>
        cases w <;> try cases ha
        cases s <;> try cases ha
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases ha
            cases rs <;> try cases ha
            dsimp only [atomGeU64] at ha
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
            subst hi
            change !((SymBool.cmp .lt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env) = true at haEv
            have hF := Anneal.InitLemmas.bool_not_true_eq_false haEv
            rw [eval_cmp_u64_lt hn hk hEnv hb] at hF
            exact nat_le_of_not_lt (of_decide_eq_false hF)
        | _ => cases ha
      | _ => cases ha
    | _ => cases ha
  | _ => cases ha

private theorem hasAtom_notGeU64 {pc : SymBool} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD)
    (hEnv : env idx = u64Val n)
    (hHas : hasAtom pc (atomNotGeU64 idx k) = true) (hEv : pc.eval env = true) :
    n < k := by
  let ⟨a, ha, haEv⟩ := hasAtom_sound hHas hEv
  cases a with
  | not inner =>
    cases inner with
    | cmp op l r =>
      cases op <;> try cases ha
      cases l with
      | var i w s =>
        cases w <;> try cases ha
        cases s <;> try cases ha
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases ha
            cases rs <;> try cases ha
            dsimp only [atomNotGeU64] at ha
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
            subst hi
            change !((SymBool.cmp .ge (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env) = true at haEv
            have hF := Anneal.InitLemmas.bool_not_true_eq_false haEv
            rw [eval_cmp_u64_ge hn hk hEnv hb] at hF
            exact nat_lt_of_not_le (of_decide_eq_false hF)
        | _ => cases ha
      | _ => cases ha
    | _ => cases ha
  | cmp op l r =>
    cases op <;> try cases ha
    cases l with
    | var i w s =>
      cases w <;> try cases ha
      cases s <;> try cases ha
      cases r with
      | lit sv =>
        cases sv with
        | mk rw rs bits =>
          cases rw <;> try cases ha
          cases rs <;> try cases ha
          dsimp only [atomNotGeU64] at ha
          have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left ha)
          have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right ha)
          subst hi
          rw [eval_cmp_u64_lt hn hk hEnv hb] at haEv
          exact of_decide_eq_true haEv
      | _ => cases ha
    | _ => cases ha
  | _ => cases ha

-- Return-value matchers
private noncomputable def isValU64 (k : Nat) : SymVal → Bool
  | .conc (.scalar ⟨.i64, false, bits⟩) => Nat.beq bits.toNat k
  | .scalar (.lit ⟨.i64, false, bits⟩) => Nat.beq bits.toNat k
  | _ => false

private theorem isValU64_eval {v : SymVal} {k : Nat} (hk : k < U64_MOD)
    (h : isValU64 k v = true) (env : SymEnv) :
    v.eval env = u64Val k := by
  cases v with
  | conc c =>
    cases c with
    | scalar sv =>
      cases sv with
      | mk w s bits =>
        cases w <;> try cases h
        cases s <;> try cases h
        dsimp only [isValU64] at h
        have hEq := Nat.eq_of_beq_eq_true h
        have hBv : bits = BitVec.ofNat 128 k := by
          rw [← hEq]; exact (bv_ofNat_toNat bits).symm
        dsimp only [SymVal.eval, u64Val]
        rw [hBv]
    | _ => cases h
  | scalar sc =>
    cases sc with
    | lit sv =>
      cases sv with
      | mk w s bits =>
        cases w <;> try cases h
        cases s <;> try cases h
        dsimp only [isValU64] at h
        have hEq := Nat.eq_of_beq_eq_true h
        dsimp only [SymVal.eval]
        rw [eval_lit_u64 env bits k hk hEq]
        rfl
    | _ => cases h
  | _ => cases h

private noncomputable def isValVarU64 (idx : Nat) : SymVal → Bool
  | .scalar (.var i .i64 false) => Nat.beq i idx
  | _ => false

private theorem isValVarU64_eval {v : SymVal} {env : SymEnv} {idx n : Nat}
    (hn : n < U64_MOD) (hEnv : env idx = u64Val n)
    (h : isValVarU64 idx v = true) :
    v.eval env = u64Val n := by
  cases v with
  | scalar sc =>
    cases sc with
    | var i w s =>
      cases w <;> try cases h
      cases s <;> try cases h
      dsimp only [isValVarU64] at h
      have hi := Nat.eq_of_beq_eq_true h
      subst hi
      dsimp only [SymVal.eval]
      rw [eval_var_u64 hn hEnv]
      rfl
    | _ => cases h
  | _ => cases h

private noncomputable def isValBool (expected : Bool) : SymVal → Bool
  | .conc (.bool b) => b == expected
  | .bool (.lit b) => b == expected
  | _ => false

private theorem isValBool_eval {v : SymVal} {expected : Bool}
    (h : isValBool expected v = true) (env : SymEnv) :
    v.eval env = .bool expected := by
  cases v with
  | conc c =>
    cases c with
    | bool b =>
      dsimp only [isValBool] at h
      cases b <;> cases expected <;> first | rfl | cases h
    | _ => cases h
  | bool sb =>
    cases sb with
    | lit b =>
      dsimp only [isValBool] at h
      cases b <;> cases expected <;> first | rfl | cases h
    | _ => cases h
  | _ => cases h

private noncomputable def isValGeU64 (idx k : Nat) : SymVal → Bool
  | .bool (.cmp .ge (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | .bool (.not (.cmp .lt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩))) =>
      Nat.beq i idx && Nat.beq bits.toNat k
  | _ => false

private theorem isValGeU64_eval {v : SymVal} {env : SymEnv} {idx n k : Nat}
    (hn : n < U64_MOD) (hk : k < U64_MOD) (hEnv : env idx = u64Val n)
    (h : isValGeU64 idx k v = true) :
    v.eval env = .bool (decide (k ≤ n)) := by
  cases v with
  | bool sb =>
    cases sb with
    | cmp op l r =>
      cases op <;> try cases h
      cases l with
      | var i w s =>
        cases w <;> try cases h
        cases s <;> try cases h
        cases r with
        | lit sv =>
          cases sv with
          | mk rw rs bits =>
            cases rw <;> try cases h
            cases rs <;> try cases h
            dsimp only [isValGeU64] at h
            have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left h)
            have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right h)
            subst hi
            dsimp only [SymVal.eval]
            rw [eval_cmp_u64_ge hn hk hEnv hb]
        | _ => cases h
      | _ => cases h
    | not inner =>
      cases inner with
      | cmp op l r =>
        cases op <;> try cases h
        cases l with
        | var i w s =>
          cases w <;> try cases h
          cases s <;> try cases h
          cases r with
          | lit sv =>
            cases sv with
            | mk rw rs bits =>
              cases rw <;> try cases h
              cases rs <;> try cases h
              dsimp only [isValGeU64] at h
              have hi := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_left h)
              have hb := Nat.eq_of_beq_eq_true (Anneal.InitLemmas.bool_and_right h)
              subst hi
              change Val.bool (!((SymBool.cmp .lt (.var i .i64 false) (.lit ⟨.i64, false, bits⟩)).eval env)) =
                .bool (decide (k ≤ n))
              rw [eval_cmp_u64_lt hn hk hEnv hb]
              cases Nat.lt_or_ge n k with
              | inl hlt =>
                rw [decide_eq_true hlt, decide_eq_false (Nat.not_le_of_gt hlt)]
                rfl
              | inr hge =>
                rw [decide_eq_false (Nat.not_lt_of_ge hge), decide_eq_true hge]
                rfl
          | _ => cases h
        | _ => cases h
      | _ => cases h
    | _ => cases h
  | _ => cases h

/-! ## Proof 1: `hubbot_policy_invariants::clamp_concurrent_jobs` (`Captured.body_0`) -/

private noncomputable def predClampJobs (lf : SymBool × SymVal) : Bool :=
  (hasAtom lf.1 (atomEqU64 0 0) && isValU64 1 lf.2) ||
  (hasAtom lf.1 (atomGtU64 0 8) && isValU64 8 lf.2) ||
  (hasAtom lf.1 (atomNotEqU64 0 0) &&
    (hasAtom lf.1 (atomNotGtU64 0 8) && isValVarU64 0 lf.2))

private theorem body0_paths_ok :
    checkPaths Captured.body_0 40 [.scalar (.var 0 .i64 false)] predClampJobs = true := rfl

private theorem clamp_jobs_valid_args_inv {args : List Val}
    (hValid : ValidEntryArgs Captured.body_0 args) :
    ∃ n : Nat, n < U64_MOD ∧ args = [u64Val n] := by
  have hMatch : checkArgsMatch args [.int .i64 false] = true := hValid
  have ⟨v1, rest1, hEq1, hChk1, hRest1⟩ := checkArgsMatch_cons_iff.mp hMatch
  have hNil := checkArgsMatch_nil_iff.mp hRest1
  have ⟨n, hn, hv1⟩ := u64_of_checkVal hChk1
  subst hEq1; subst hNil; subst hv1
  exact ⟨n, hn, rfl⟩

private theorem clamp_jobs_executes_spec (n : Nat) (hn : n < U64_MOD) :
    let args : List Val := [u64Val n]
    ∃ ret : ScalarVal,
      Executes Captured.body_0
        (mkState 0 0 (initLocalsLoop Captured.body_0 args 0 Captured.body_0.locals))
        (.scalar ret) ∧
      Spec.clampConcurrentJobsContract.postReturn { args := args }
        ⟨.scalar ret, ⟨[]⟩⟩ := by
  let env := env1 (u64Val n)
  have hEnv0 : env 0 = u64Val n := rfl
  have hArgs : ([.scalar (.var 0 .i64 false)] : List SymVal).map (SymVal.eval env) =
      [u64Val n] := by
    dsimp only [List.map, SymVal.eval]
    rw [eval_var_u64 hn hEnv0]; rfl
  let ⟨lf, hPred, hEv, hExec⟩ := runPaths_check_sound body0_paths_ok env
  rw [hArgs] at hExec
  unfold predClampJobs at hPred
  cases hC1 : (hasAtom lf.1 (atomEqU64 0 0) && isValU64 1 lf.2) with
  | true =>
    have hEq0 := hasAtom_eqU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hC1) hEv
    have hV := isValU64_eval (by decide) (Anneal.InitLemmas.bool_and_right hC1) env
    rw [hV] at hExec
    refine ⟨⟨.i64, false, BitVec.ofNat 128 1⟩, hExec, ?_⟩
    dsimp only [Spec.clampConcurrentJobsContract, u64Val, scalarAsInt]
    rw [decodeScalar_u64 1 (by decide), decodeScalar_u64 n hn, hEq0]
    exact
      ⟨(Anneal.InitLemmas.int_ofNat_le_iff 1 1).mpr (by decide),
       (Anneal.InitLemmas.int_ofNat_le_iff 1 8).mpr (by decide),
       fun _ => rfl,
       fun h => False.elim ((by decide : ¬ ((1 : Nat) ≤ 0)) ((Anneal.InitLemmas.int_ofNat_le_iff 1 0).mp h.1)),
       fun h => False.elim ((by decide : ¬ ((8 : Nat) < 0)) ((Anneal.InitLemmas.int_ofNat_lt_iff 8 0).mp h))⟩
  | false =>
    rw [hC1, bool_false_or] at hPred
    cases hC2 : (hasAtom lf.1 (atomGtU64 0 8) && isValU64 8 lf.2) with
    | true =>
      have hGt8 := hasAtom_gtU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hC2) hEv
      have hV := isValU64_eval (by decide) (Anneal.InitLemmas.bool_and_right hC2) env
      rw [hV] at hExec
      refine ⟨⟨.i64, false, BitVec.ofNat 128 8⟩, hExec, ?_⟩
      dsimp only [Spec.clampConcurrentJobsContract, u64Val, scalarAsInt]
      rw [decodeScalar_u64 8 (by decide), decodeScalar_u64 n hn]
      refine
        ⟨(Anneal.InitLemmas.int_ofNat_le_iff 1 8).mpr (by decide),
         (Anneal.InitLemmas.int_ofNat_le_iff 8 8).mpr (by decide),
         ?_, ?_, fun _ => rfl⟩
      · intro h0
        have hn0 : n = 0 := Int.ofNat.inj (h0 : Int.ofNat n = Int.ofNat 0)
        rw [hn0] at hGt8
        exact False.elim ((by decide : ¬ ((8 : Nat) < 0)) hGt8)
      · intro hRange
        exact False.elim (Nat.not_lt_of_ge ((Anneal.InitLemmas.int_ofNat_le_iff n 8).mp hRange.2) hGt8)
    | false =>
      rw [hC2, bool_false_or] at hPred
      have hNe0 := hasAtom_notEqU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hPred) hEv
      have hR1 := Anneal.InitLemmas.bool_and_right hPred
      have hLe8 := hasAtom_notGtU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hR1) hEv
      have hV := isValVarU64_eval hn hEnv0 (Anneal.InitLemmas.bool_and_right hR1)
      rw [hV] at hExec
      refine ⟨⟨.i64, false, BitVec.ofNat 128 n⟩, hExec, ?_⟩
      dsimp only [Spec.clampConcurrentJobsContract, u64Val, scalarAsInt]
      rw [decodeScalar_u64 n hn]
      exact
        ⟨(Anneal.InitLemmas.int_ofNat_le_iff 1 n).mpr (nat_ge_one_of_ne_zero hNe0),
         (Anneal.InitLemmas.int_ofNat_le_iff n 8).mpr hLe8,
         fun h0 => False.elim (hNe0 (Int.ofNat.inj (h0 : Int.ofNat n = Int.ofNat 0))),
         fun _ => rfl,
         fun hGt => False.elim (Nat.not_lt_of_ge hLe8 ((Anneal.InitLemmas.int_ofNat_lt_iff 8 n).mp hGt))⟩

private theorem clamp_jobs_contract_satisfied :
    BodyContractSatisfied Captured.program 0 Captured.body_0
      Spec.clampConcurrentJobsContract := by
  refine ⟨rfl, rfl, fun args hValid => ?_⟩
  let ⟨n, hn, hArgs⟩ := clamp_jobs_valid_args_inv hValid
  subst hArgs
  let ⟨ret, hExec, hPost⟩ := clamp_jobs_executes_spec n hn
  have ⟨hWf, hNDiv, hBeh⟩ :=
    totalNormal_of_executes (p := Captured.program) (defId := 0) rfl rfl hValid hExec rfl
  refine ⟨fun _ => hWf, fun _ => ⟨fun out hOut => ?_, fun _ => hNDiv⟩⟩
  rw [hBeh out hOut]
  exact hPost

private theorem clamp_jobs_body_verified :
    BodyVerified Captured.program 0 Captured.body_0
      (Spec.specs.safety Captured.body_0.identity) := by
  refine ⟨rfl, rfl, fun args hValid _ => ?_⟩
  exact (clamp_jobs_contract_satisfied.2.2 args hValid).1 (fun h => by cases h)

private theorem clamp_jobs_pre_inhabited :
    ContractPreInhabited Captured.body_0 Spec.clampConcurrentJobsContract := by
  refine ⟨[u64Val 0], ?_, ⟨(fun h => by cases h), trivial⟩⟩
  dsimp only [ValidEntryArgs]
  exact checkArgsMatch_cons_iff.mpr
    ⟨u64Val 0, [], rfl, checkVal_scalar_of_toNat_lt (nat_lt_u64_toNat 0 (by decide)), rfl⟩

/-! ## Proof 2: `hubbot_policy_invariants::clamp_staged_batch` (`Captured.body_1`) -/

private noncomputable def predClampBatch (lf : SymBool × SymVal) : Bool :=
  (hasAtom lf.1 (atomGtU64 0 10) && isValU64 10 lf.2) ||
  (hasAtom lf.1 (atomNotGtU64 0 10) && isValVarU64 0 lf.2)

private theorem body1_paths_ok :
    checkPaths Captured.body_1 32 [.scalar (.var 0 .i64 false)] predClampBatch = true := rfl

private theorem clamp_batch_valid_args_inv {args : List Val}
    (hValid : ValidEntryArgs Captured.body_1 args) :
    ∃ n : Nat, n < U64_MOD ∧ args = [u64Val n] := by
  have hMatch : checkArgsMatch args [.int .i64 false] = true := hValid
  have ⟨v1, rest1, hEq1, hChk1, hRest1⟩ := checkArgsMatch_cons_iff.mp hMatch
  have hNil := checkArgsMatch_nil_iff.mp hRest1
  have ⟨n, hn, hv1⟩ := u64_of_checkVal hChk1
  subst hEq1; subst hNil; subst hv1
  exact ⟨n, hn, rfl⟩

private theorem clamp_batch_executes_spec (n : Nat) (hn : n < U64_MOD) :
    let args : List Val := [u64Val n]
    ∃ ret : ScalarVal,
      Executes Captured.body_1
        (mkState 0 0 (initLocalsLoop Captured.body_1 args 0 Captured.body_1.locals))
        (.scalar ret) ∧
      Spec.clampStagedBatchContract.postReturn { args := args }
        ⟨.scalar ret, ⟨[]⟩⟩ := by
  let env := env1 (u64Val n)
  have hEnv0 : env 0 = u64Val n := rfl
  have hArgs : ([.scalar (.var 0 .i64 false)] : List SymVal).map (SymVal.eval env) =
      [u64Val n] := by
    dsimp only [List.map, SymVal.eval]
    rw [eval_var_u64 hn hEnv0]; rfl
  let ⟨lf, hPred, hEv, hExec⟩ := runPaths_check_sound body1_paths_ok env
  rw [hArgs] at hExec
  unfold predClampBatch at hPred
  cases hC1 : (hasAtom lf.1 (atomGtU64 0 10) && isValU64 10 lf.2) with
  | true =>
    have hGt10 := hasAtom_gtU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hC1) hEv
    have hV := isValU64_eval (by decide) (Anneal.InitLemmas.bool_and_right hC1) env
    rw [hV] at hExec
    refine ⟨⟨.i64, false, BitVec.ofNat 128 10⟩, hExec, ?_⟩
    dsimp only [Spec.clampStagedBatchContract, u64Val, scalarAsInt]
    rw [decodeScalar_u64 10 (by decide), decodeScalar_u64 n hn]
    exact
      ⟨(Anneal.InitLemmas.int_ofNat_le_iff 10 10).mpr (by decide),
       fun hLe => False.elim (Nat.not_lt_of_ge ((Anneal.InitLemmas.int_ofNat_le_iff n 10).mp hLe) hGt10),
       fun _ => rfl⟩
  | false =>
    rw [hC1, bool_false_or] at hPred
    have hLe10 := hasAtom_notGtU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hPred) hEv
    have hV := isValVarU64_eval hn hEnv0 (Anneal.InitLemmas.bool_and_right hPred)
    rw [hV] at hExec
    refine ⟨⟨.i64, false, BitVec.ofNat 128 n⟩, hExec, ?_⟩
    dsimp only [Spec.clampStagedBatchContract, u64Val, scalarAsInt]
    rw [decodeScalar_u64 n hn]
    exact
      ⟨(Anneal.InitLemmas.int_ofNat_le_iff n 10).mpr hLe10,
       fun _ => rfl,
       fun hGt => False.elim (Nat.not_lt_of_ge hLe10 ((Anneal.InitLemmas.int_ofNat_lt_iff 10 n).mp hGt))⟩

private theorem clamp_batch_contract_satisfied :
    BodyContractSatisfied Captured.program 1 Captured.body_1
      Spec.clampStagedBatchContract := by
  refine ⟨rfl, rfl, fun args hValid => ?_⟩
  let ⟨n, hn, hArgs⟩ := clamp_batch_valid_args_inv hValid
  subst hArgs
  let ⟨ret, hExec, hPost⟩ := clamp_batch_executes_spec n hn
  have ⟨hWf, hNDiv, hBeh⟩ :=
    totalNormal_of_executes (p := Captured.program) (defId := 1) rfl rfl hValid hExec rfl
  refine ⟨fun _ => hWf, fun _ => ⟨fun out hOut => ?_, fun _ => hNDiv⟩⟩
  rw [hBeh out hOut]
  exact hPost

private theorem clamp_batch_body_verified :
    BodyVerified Captured.program 1 Captured.body_1
      (Spec.specs.safety Captured.body_1.identity) := by
  refine ⟨rfl, rfl, fun args hValid _ => ?_⟩
  exact (clamp_batch_contract_satisfied.2.2 args hValid).1 (fun h => by cases h)

private theorem clamp_batch_pre_inhabited :
    ContractPreInhabited Captured.body_1 Spec.clampStagedBatchContract := by
  refine ⟨[u64Val 0], ?_, ⟨(fun h => by cases h), trivial⟩⟩
  dsimp only [ValidEntryArgs]
  exact checkArgsMatch_cons_iff.mpr
    ⟨u64Val 0, [], rfl, checkVal_scalar_of_toNat_lt (nat_lt_u64_toNat 0 (by decide)), rfl⟩

/-! ## Proof 3: `hubbot_policy_invariants::should_reject_bot_reply` (`Captured.body_2`) -/

private noncomputable def predRetTrue (lf : SymBool × SymVal) : Bool :=
  isValBool true lf.2

private noncomputable def predRejectTrueFalse (lf : SymBool × SymVal) : Bool :=
  isValGeU64 0 2 lf.2 ||
  (hasAtom lf.1 (atomGeU64 0 2) && isValBool true lf.2) ||
  (hasAtom lf.1 (atomNotGeU64 0 2) && isValBool false lf.2)

private theorem body2_paths_ff :
    checkPaths Captured.body_2 32
      [.conc (.bool false), .conc (.bool false), .scalar (.var 0 .i64 false)]
      predRetTrue = true := rfl

private theorem body2_paths_ft :
    checkPaths Captured.body_2 32
      [.conc (.bool false), .conc (.bool true), .scalar (.var 0 .i64 false)]
      predRetTrue = true := rfl

private theorem body2_paths_tt :
    checkPaths Captured.body_2 32
      [.conc (.bool true), .conc (.bool true), .scalar (.var 0 .i64 false)]
      predRetTrue = true := rfl

private theorem body2_paths_tf :
    checkPaths Captured.body_2 32
      [.conc (.bool true), .conc (.bool false), .scalar (.var 0 .i64 false)]
      predRejectTrueFalse = true := rfl

private theorem reject_reply_valid_args_inv {args : List Val}
    (hValid : ValidEntryArgs Captured.body_2 args) :
    ∃ (hasMatchingOutreach targetIsHost : Bool) (n : Nat),
      n < U64_MOD ∧
      args = [.bool hasMatchingOutreach, .bool targetIsHost, u64Val n] := by
  have hMatch : checkArgsMatch args [.bool, .bool, .int .i64 false] = true := hValid
  have ⟨v1, r1, h1, c1, hr1⟩ := checkArgsMatch_cons_iff.mp hMatch
  have ⟨b1, hb1⟩ := checkVal_bool_iff.mp c1
  have ⟨v2, r2, h2, c2, hr2⟩ := checkArgsMatch_cons_iff.mp hr1
  have ⟨b2, hb2⟩ := checkVal_bool_iff.mp c2
  have ⟨v3, r3, h3, c3, hr3⟩ := checkArgsMatch_cons_iff.mp hr2
  have ⟨n, hn, hv3⟩ := u64_of_checkVal c3
  have hNil := checkArgsMatch_nil_iff.mp hr3
  subst h1; subst hb1; subst h2; subst hb2; subst h3; subst hv3; subst hNil
  exact ⟨b1, b2, n, hn, rfl⟩

private theorem reject_reply_executes_spec
    (hasMatchingOutreach targetIsHost : Bool) (n : Nat) (hn : n < U64_MOD) :
    let args : List Val := [.bool hasMatchingOutreach, .bool targetIsHost, u64Val n]
    ∃ ret : Bool,
      Executes Captured.body_2
        (mkState 0 0 (initLocalsLoop Captured.body_2 args 0 Captured.body_2.locals))
        (.bool ret) ∧
      Spec.shouldRejectBotReplyContract.postReturn { args := args }
        ⟨.bool ret, ⟨[]⟩⟩ := by
  let env := env1 (u64Val n)
  have hEnv0 : env 0 = u64Val n := rfl
  cases hasMatchingOutreach with
  | false =>
    cases targetIsHost with
    | false =>
      have hArgs :
          ([.conc (.bool false), .conc (.bool false), .scalar (.var 0 .i64 false)] : List SymVal).map
            (SymVal.eval env) = [.bool false, .bool false, u64Val n] := by
        dsimp only [List.map, SymVal.eval]
        rw [eval_var_u64 hn hEnv0]; rfl
      let ⟨lf, hPred, _, hExec⟩ := runPaths_check_sound body2_paths_ff env
      unfold predRetTrue at hPred
      rw [hArgs, isValBool_eval hPred env] at hExec
      refine ⟨true, hExec, ?_⟩
      dsimp only [Spec.shouldRejectBotReplyContract]
      exact ⟨fun _ => Or.inl rfl, fun _ => rfl⟩
    | true =>
      have hArgs :
          ([.conc (.bool false), .conc (.bool true), .scalar (.var 0 .i64 false)] : List SymVal).map
            (SymVal.eval env) = [.bool false, .bool true, u64Val n] := by
        dsimp only [List.map, SymVal.eval]
        rw [eval_var_u64 hn hEnv0]; rfl
      let ⟨lf, hPred, _, hExec⟩ := runPaths_check_sound body2_paths_ft env
      unfold predRetTrue at hPred
      rw [hArgs, isValBool_eval hPred env] at hExec
      refine ⟨true, hExec, ?_⟩
      dsimp only [Spec.shouldRejectBotReplyContract]
      exact ⟨fun _ => Or.inl rfl, fun _ => rfl⟩
  | true =>
    cases targetIsHost with
    | true =>
      have hArgs :
          ([.conc (.bool true), .conc (.bool true), .scalar (.var 0 .i64 false)] : List SymVal).map
            (SymVal.eval env) = [.bool true, .bool true, u64Val n] := by
        dsimp only [List.map, SymVal.eval]
        rw [eval_var_u64 hn hEnv0]; rfl
      let ⟨lf, hPred, _, hExec⟩ := runPaths_check_sound body2_paths_tt env
      unfold predRetTrue at hPred
      rw [hArgs, isValBool_eval hPred env] at hExec
      refine ⟨true, hExec, ?_⟩
      dsimp only [Spec.shouldRejectBotReplyContract]
      exact ⟨fun _ => Or.inr (Or.inl rfl), fun _ => rfl⟩
    | false =>
      have hArgs :
          ([.conc (.bool true), .conc (.bool false), .scalar (.var 0 .i64 false)] : List SymVal).map
            (SymVal.eval env) = [.bool true, .bool false, u64Val n] := by
        dsimp only [List.map, SymVal.eval]
        rw [eval_var_u64 hn hEnv0]; rfl
      let ⟨lf, hPred, hEv, hExec⟩ := runPaths_check_sound body2_paths_tf env
      rw [hArgs] at hExec
      unfold predRejectTrueFalse at hPred
      cases hC1 : isValGeU64 0 2 lf.2 with
      | true =>
        rw [isValGeU64_eval hn (by decide) hEnv0 hC1] at hExec
        refine ⟨decide (2 ≤ n), hExec, ?_⟩
        dsimp only [Spec.shouldRejectBotReplyContract, u64Val, scalarAsInt]
        rw [decodeScalar_u64 n hn]
        constructor
        · intro hT
          exact Or.inr (Or.inr ((Anneal.InitLemmas.int_ofNat_le_iff 2 n).mpr (of_decide_eq_true hT)))
        · intro hDisj
          cases hDisj with
          | inl hF => cases hF
          | inr hRest =>
            cases hRest with
            | inl hT => cases hT
            | inr hGe =>
              exact decide_eq_true ((Anneal.InitLemmas.int_ofNat_le_iff 2 n).mp hGe)
      | false =>
        rw [hC1, bool_false_or] at hPred
        cases hC2 : (hasAtom lf.1 (atomGeU64 0 2) && isValBool true lf.2) with
        | true =>
          have hGe2 := hasAtom_geU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hC2) hEv
          rw [isValBool_eval (Anneal.InitLemmas.bool_and_right hC2) env] at hExec
          refine ⟨true, hExec, ?_⟩
          dsimp only [Spec.shouldRejectBotReplyContract, u64Val, scalarAsInt]
          rw [decodeScalar_u64 n hn]
          exact ⟨fun _ => Or.inr (Or.inr ((Anneal.InitLemmas.int_ofNat_le_iff 2 n).mpr hGe2)),
                 fun _ => rfl⟩
        | false =>
          rw [hC2, bool_false_or] at hPred
          have hLt2 := hasAtom_notGeU64 hn (by decide) hEnv0 (Anneal.InitLemmas.bool_and_left hPred) hEv
          rw [isValBool_eval (Anneal.InitLemmas.bool_and_right hPred) env] at hExec
          refine ⟨false, hExec, ?_⟩
          dsimp only [Spec.shouldRejectBotReplyContract, u64Val, scalarAsInt]
          rw [decodeScalar_u64 n hn]
          constructor
          · intro hF; cases hF
          · intro hDisj
            cases hDisj with
            | inl hF => cases hF
            | inr hRest =>
              cases hRest with
              | inl hT => cases hT
              | inr hGe =>
                exact False.elim (Nat.not_lt_of_ge ((Anneal.InitLemmas.int_ofNat_le_iff 2 n).mp hGe) hLt2)

private theorem reject_reply_contract_satisfied :
    BodyContractSatisfied Captured.program 2 Captured.body_2
      Spec.shouldRejectBotReplyContract := by
  refine ⟨rfl, rfl, fun args hValid => ?_⟩
  let ⟨hasMatchingOutreach, targetIsHost, n, hn, hArgs⟩ := reject_reply_valid_args_inv hValid
  subst hArgs
  let ⟨ret, hExec, hPost⟩ := reject_reply_executes_spec hasMatchingOutreach targetIsHost n hn
  have ⟨hWf, hNDiv, hBeh⟩ :=
    totalNormal_of_executes (p := Captured.program) (defId := 2) rfl rfl hValid hExec rfl
  refine ⟨fun _ => hWf, fun _ => ⟨fun out hOut => ?_, fun _ => hNDiv⟩⟩
  rw [hBeh out hOut]
  exact hPost

private theorem reject_reply_body_verified :
    BodyVerified Captured.program 2 Captured.body_2
      (Spec.specs.safety Captured.body_2.identity) := by
  refine ⟨rfl, rfl, fun args hValid _ => ?_⟩
  exact (reject_reply_contract_satisfied.2.2 args hValid).1 (fun h => by cases h)

private theorem reject_reply_pre_inhabited :
    ContractPreInhabited Captured.body_2 Spec.shouldRejectBotReplyContract := by
  refine ⟨[.bool false, .bool false, u64Val 0], ?_, ⟨(fun h => by cases h), trivial⟩⟩
  dsimp only [ValidEntryArgs]
  exact checkArgsMatch_cons_iff.mpr
    ⟨.bool false, [.bool false, u64Val 0], rfl, checkVal_bool_iff.mpr ⟨false, rfl⟩,
     checkArgsMatch_cons_iff.mpr
       ⟨.bool false, [u64Val 0], rfl, checkVal_bool_iff.mpr ⟨false, rfl⟩,
        checkArgsMatch_cons_iff.mpr
          ⟨u64Val 0, [], rfl,
           checkVal_scalar_of_toNat_lt (nat_lt_u64_toNat 0 (by decide)), rfl⟩⟩⟩

/-! ## Top-Level `CrateTheorem` Verification -/

public theorem verify : Expected.claim := by
  refine ⟨rfl, rfl, rfl, rfl, rfl, rfl, ?_, ?_⟩
  · intro defId body found
    cases defId with
    | zero =>
      have same : Captured.body_0 = body := Option.some.inj found
      subst same
      exact clamp_jobs_body_verified
    | succ defId =>
      cases defId with
      | zero =>
        have same : Captured.body_1 = body := Option.some.inj found
        subst same
        exact clamp_batch_body_verified
      | succ defId =>
        cases defId with
        | zero =>
          have same : Captured.body_2 = body := Option.some.inj found
          subst same
          exact reject_reply_body_verified
        | succ _ => cases found
  · refine ⟨rfl, ?_, ?_, ?_, trivial⟩
    · exact ⟨0, Captured.body_0, rfl, rfl, rfl,
        clamp_jobs_contract_satisfied, fun _ => clamp_jobs_pre_inhabited⟩
    · exact ⟨1, Captured.body_1, rfl, rfl, rfl,
        clamp_batch_contract_satisfied, fun _ => clamp_batch_pre_inhabited⟩
    · exact ⟨2, Captured.body_2, rfl, rfl, rfl,
        reject_reply_contract_satisfied, fun _ => reject_reply_pre_inhabited⟩

end Proof
