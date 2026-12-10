# Formal Papers (`v4.36.0`) Utilization & Governance Guide

> **Auto-Lab Ecosystem Role**: Layer `L5` governance and semantic index connecting [`google-deepmind/formal-papers`](https://github.com/google-deepmind/formal-papers) (`Apache-2.0`, Lean `v4.36.0`) and `PaperLib` across Auto-Lab's 7 layers and scientific domains.

---

## 1. Corpus Scope & Verified `v4.36.0` Totals

[`lab_atlas/formal_papers_bridge.py`](../lab_atlas/formal_papers_bridge.py) indexes the official [`google-deepmind/formal-papers`](https://github.com/google-deepmind/formal-papers) release (`pinned_tag = "v4.36.0"`, toolchain `leanprover/lean4:v4.36.0`, manifest SHA-256 `425015e1bafce7e208bf3dbe02e98205f6d9fc61696bc246c75424f177744a36`) distilled into [`lab_atlas/resources/formal_papers_autolab_summary.json`](../lab_atlas/resources/formal_papers_autolab_summary.json):

| Metric | Verified `v4.36.0` Count | Notes |
|---|---:|---|
| Released open-source packages | `24,205` | Allowlist-verified packages across `23` active (`42` defined) `formal-papers-<period>` repositories out of ~`28,000` works |
| Shared `PaperLib` modules | `84,032` | `79,911,532` lines of reusable Lean 4 definitions, structures, and theorems |
| Total Lean declarations | `12,489,984` | Across `PaperLib`, `TauCeti`, `Mathlib`, `Cslib`, and paper packages (`180,998,880` paper LOC) |
| `@[megatheorem]` axioms | `3,579` | Literature theorems stated as private Lean axioms pending full upstream proof |
| **Auto-Lab utilizable subset** | **`9,532` papers / `2,687,320` theorems** | Directly applicable across chemistry, biology, materials, fluids, control/robotics, conformal ML, and formal verification |

---

## 2. Partition Across the 5 Auto-Lab Domain Buckets (`9,532` Papers)

| Domain Bucket | arXiv Categories | Papers | Theorems | `standard` (`0` errata) | `has_errata` | `is_disproof` | Representative `PaperLib` Modules |
|---|---|---:|---:|---:|---:|---:|---|
| `1_chem_qbio_biophys` | `physics.chem-ph`, `physics.bio-ph`, `physics.med-ph`, `physics.atom-ph`, `q-bio.*` | `129` | `36,029` | `24` | `105` | `99` | `PaperLib.Analysis.ODE.MassAction`, `PaperLib.CategoryTheory.HigherDimensional.StructuredCospan`, `PaperLib.Algebra.Semiring.Provenance` |
| `2_materials_condmat_fluid_comp` | `cond-mat.*`, `physics.flu-dyn`, `physics.comp-ph`, `math-ph`, `nlin.*` | `792` | `242,702` | `101` | `691` | `665` | `PaperLib.Analysis.Matrix.ContinuumStrain`, `PaperLib.Analysis.ODE.Floquet`, `PaperLib.Analysis.PDE.IncompressibleFluid` |
| `3_optimization_control_robotics` | `math.OC`, `eess.SY`, `cs.RO`, `cs.MA`, `cs.SY` | `2,783` | `762,761` | `376` | `2,407` | `2,315` | `PaperLib.Optimization.Control.StateRollout`, `PaperLib.Optimization.Control.DiscreteLyapunov.Stein`, `PaperLib.Optimization.TrustRegion.ProjectedGradient` |
| `4_ml_conformal_stats_prob` | `cs.LG`, `stat.ML`, `math.ST`, `stat.ME`, `math.PR`, `cs.AI`, `physics.data-an` | `2,791` | `748,445` | `527` | `2,263` | `2,146` | `PaperLib.Probability.Coupling.MaximalCoupling`, `PaperLib.Statistics.HighDimensional.SparseRegression`, `PaperLib.InformationTheory.Entropy.Shannon` |
| `5_formal_logic_verification_alg` | `cs.LO`, `math.LO`, `cs.PL`, `cs.FL`, `cs.DS`, `cs.DM`, `cs.SC`, `math.NA` | `3,037` | `897,383` | `664` | `2,372` | `2,179` | `PaperLib.ModelTheory.Decidability.ProofSystem`, `PaperLib.Combinatorics.Digraph.Acyclic`, `PaperLib.NumericalAnalysis.ModelReduction.Deim` |

---

## 3. Mapping to Auto-Lab's 7 Layers & Scientific Domains

`resolve_layer_or_domain(...)` maps Auto-Lab's 7 operational layers and scientific arenas directly onto curated `PaperLib` modules and `CC-BY-4.0` / `CC0-1.0` flagship packages:

1. **`L6 Epistemic` (`L6_Epistemic`)** -> `lab-ask-why`, `lab-decide`, `YLM`: split-conformal coverage guarantees, Bayesian experimental design, and epistemic formalizability routing.
2. **`L5 Executive/Scheduling` (`L5_Executive_Scheduling`)** -> `lab-automation-atlas`, `labshift`, `buy-or-make`: job-shop workcell scheduling, bounded SPDX license-lattice verification, and retrosynthetic make-vs-buy DAG optimization.
3. **`L4 Twin/Verification` (`L4_Twin_Verification`)** -> `lab-verify`, `lab-rehearsal`, `lab-attrib`, `WignerFlow`: Lean 4 kernel invariant verification, NNLS spectral deconvolution bounds, and PDE digital-twin certificates.
4. **`L3 Post-Training` (`L3_Post_Training`)** -> `labbench-posttrain`, `twinstep`, `labfill`: obstruction-aware RLVR reward shaping, formal counterexample mining from `is_disproof` packages, and prefix-rollback `Try-Again` decoding.
5. **`L2/L1/L0 Embodied & Robotics` (`L2_L1_L0_Embodied_Robotics`)** -> `assayfold`, `lab-ears`, `ouroboros-ocsr`, `stepbot`, `lab-hands`, `lab-feet`, `equivariant-gpu-lab`: discrete Lyapunov stability, deck state rollouts, and closed-loop sensor interlocks.
6. **`Computational Chemistry & Materials` (`Computational_Chemistry_Materials`)** -> `WignerFlow`, `equivariant-gpu-lab`, `lab-rehearsal`, `lab-attrib`: Wegscheider-Hess thermodynamic cycles, Korn elasticity, continuum strain, and microfluidic flow bounds.
7. **`Quantitative Biology & Reaction Networks` (`Quantitative_Biology_Reaction_Networks`)** -> `assayfold`, `stepbot`, `lab-ask-why`, `lab-ears`: structured cospan reaction networks, mass-action planar equilibria, provenance semirings, and empirical wet-lab scope boundaries.

---

## 4. Fail-Closed Dual-License & Axiom-Tier Governance

`evaluate_formal_paper_governance(...)` enforces two orthogonal fail-closed gates:

### 4.1 Dual-Layer SPDX License Conjunction
Every package combines:
- **Formalization Wrapper License**: `Apache-2.0` (`google-deepmind/formal-papers` and all `formal-papers-<period>` repositories). Any missing or non-`Apache-2.0` wrapper license halts immediately (`rule_violated="wrapper_license_not_apache2"`).
- **Underlying Source Paper License**: across the `24,205` released works, `22,288` carry `CC BY 4.0` (`CC-BY-4.0`), `1,289` carry `CC0 1.0` (`CC0-1.0`), `518` carry `CC BY 3.0` (`CC-BY-3.0`), and `110` are `Public Domain` (`CC0-1.0` policy class). Conjoined via [`lab_atlas/spdx.py`](../lab_atlas/spdx.py), any `NOASSERTION`, `CC-BY-NC-*`, `CC-BY-ND-*`, unknown license, or `is_opensource=False` record is blocked fail-closed.

### 4.2 Three-Regime Axiom & Errata Gate
- **`STANDARD_AXIOM_FREE` (`5,053` papers)**: `axiom_tier == "standard"`, `megatheorem_count == 0`, `has_errata == False`, `is_disproof == False`, `has_sorry == False`, using strictly Lean's 3 standard axioms (`propext`, `Classical.choice`, `Quot.sound`). Admitted for `axiom_free_kernel_proof`.
- **`MEGATHEOREM_BACKED` (`82` papers / `3,579` library `@[megatheorem]` axioms)**: depends on private Lean axioms representing unproved literature theorems. **Always blocked** for `axiom_free_kernel_proof` (`rule_violated="megatheorem_axiom_dependency_blocked"`), and admitted for `megatheorem_conditional_proof` only when `allow_megatheorems=True`.
- **`FORMALIZATION_NOTES_WITH_ERRATA` / `DISPROOF_OR_COUNTEREXAMPLE_NOTES` (`19,137` errata / `17,899` disproof papers)**: AI-generated formalization notes document omitted tacit hypotheses, definition adjustments, or formal counterexamples refuting informal statements as literally written. **Always blocked** for `axiom_free_kernel_proof` (`rule_violated="errata_or_disproof_blocked_for_axiom_free_proof"`), and admitted for `counterexample_and_obstruction_training` only when `notes_inspected=True` (`must_inspect_section="## Formalization Notes"`).

---

## 5. CLI Usage

```bash
# 1. Inspect corpus totals and Auto-Lab utilization partition
python -m lab_atlas.formal_papers_bridge summary
python -m lab_atlas.formal_papers_bridge summary --json

# 2. Query any of the 7 Auto-Lab layers or scientific domains
python -m lab_atlas.formal_papers_bridge layer all
python -m lab_atlas.formal_papers_bridge layer "L4 Twin/Verification" --json
python -m lab_atlas.formal_papers_bridge layer "Quantitative Biology & Reaction Networks"

# 3. Inspect flagship CC-BY-4.0 / CC0-1.0 papers for a specific Auto-Lab repository
python -m lab_atlas.formal_papers_bridge repo lab-verify --json
python -m lab_atlas.formal_papers_bridge repo assayfold

# 4. Run fail-closed license & axiom-tier governance checks
python -m lab_atlas.formal_papers_bridge govern --source-license CC-BY-4.0 --axiom-tier standard --purpose axiom_free_kernel_proof
python -m lab_atlas.formal_papers_bridge govern --axiom-tier megatheorems --megatheorem-count 1 --purpose axiom_free_kernel_proof
python -m lab_atlas.formal_papers_bridge govern --axiom-tier notes --has-errata --is-disproof --notes-inspected --purpose counterexample_and_obstruction_training
```
