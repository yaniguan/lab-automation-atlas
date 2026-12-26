# Fuzzy Natural-Language Lexicon (`fuzzy-lexicon/v1`) and `ProtoIR v1` Alignment

This note records how the 15 core Auto-Lab repositories map ambiguous wet-lab natural language and cross-repo shorthand terms onto the shared `fuzzy-lexicon/v1` catalog and `ProtoIR v1` intermediate representation introduced in [auto-lab PR #38](https://github.com/yaniguan/auto-lab/pull/38).

> Note: Catalog counts and generated tables in `README.md` and `atlas.json` are intentionally untouched here (tracked separately under open issue #46).

## Canonical Fixed-Point Lexicon (`auto-lab/catalog/fuzzy_lexicon_v1.json`)

Every fuzzy quantity is represented as an integer-scaled trapezoidal distribution `<supp_lo, core_lo, core_hi, supp_hi>` and only defuzzified during final hardware lowering:

| Token | Bounds (`supp_lo, core_lo, core_hi, supp_hi`) | Unit | Disambiguation / Policy |
|---|---|---|---|
| `~roomTemp` | `<180, 210, 240, 270>` | `0.1 C` | Uppercase `RT` only; excludes `RT-PCR`, `RT-qPCR`, `RT enzyme`, `RT reaction`. |
| `~coldRoom` | `<20, 35, 50, 80>` | `0.1 C` | Refrigerated cabinet (`2-8 C`). |
| `~onIce` | `<0, 0, 20, 40>` | `0.1 C` | Distinct from `~dryIce` (`<-800, -790, -780, -760>`). |
| `~warm` | `<300, 350, 420, 500>` | `0.1 C` | Never collapse to `~roomTemp`; triggers denaturation check above `42 C`. |
| `~overnight` | `<28800, 43200, 50400, 64800>` | `s` | `8-18 h` support, `12-14 h` core; check unsealed evaporation upper tail. |
| `~brieflyWash` | `<10, 20, 45, 90>` | `s` | Contextual key `briefly@wash`. |
| `~brieflyDry` | `<180, 600, 900, 1200>` | `s` | Contextual key `briefly@dry` (supports contextual meet). |
| `~brieflySpin` | `<2, 5, 10, 15>` | `s` | Contextual key `briefly@spin`; requires rotor balance. |
| `~brieflyVortex` | `<2, 5, 10, 20>` | `s` | Contextual key `briefly@vortex`; subject to cargo shear limits. |
| `~quickly` | `<0, 5, 15, 30>` | `s` | Quench / handoff lag envelope. |
| `~gently` / `~mixWell` / `~vigorously` | `<40..240>` / `<180..750>` / `<800..2500>` | `s^-1` | Checked against 4-tier cargo fragility limits (`3000 / 900 / 600 / 350 s^-1`). |

## Repository Alignment Surface

| Layer | Repository | Alignment Role |
|---|---|---|
| Hub | [auto-lab](https://github.com/yaniguan/auto-lab) | Single-source `catalog/fuzzy_lexicon_v1.json`, codegen, Lean 4 `ProtoIRv1`, compiler & tests. |
| `L6` | [lab-ask-why](https://github.com/yaniguan/lab-ask-why) | Routes epistemic strata and ambiguous wet-lab cues to `ProtoIR v1` `HoleKindV1` categories. |
| `L6` | [lab-decide](https://github.com/yaniguan/lab-decide) | Emits explicit exchangeability tacit-assumption provenance aligned with `EMPIRICAL_ORACLE`. |
| `L5` | [labshift](https://github.com/yaniguan/labshift) | Adds extended `FuzzyLexicon` entries and documents `57600` vs `64800 s` overnight tail drift. |
| `L5` | [buy-or-make](https://github.com/yaniguan/buy-or-make) | Rejects unquantified reagent phrasing (`a splash`, `catalytic amount`, `q.s.`) fail-closed. |
| `L4` | [lab-verify](https://github.com/yaniguan/lab-verify) | Preserves unknown ops and flags missing liquid volumes instead of fabricating defaults. |
| `L4` | [lab-rehearsal](https://github.com/yaniguan/lab-rehearsal) | Adds extended lexicon entries and `viscousGlycerol` (`900 s^-1`) shear cap. |
| `L4` | [lab-attrib](https://github.com/yaniguan/lab-attrib) | Exports `AssayTelemetry` verdicts as `ProtoIR v1` Stratum 3 empirical-oracle certificates. |
| `L3` | [twinstep](https://github.com/yaniguan/twinstep) | Aligns `~briefly` from `<15,30,60,120>` to `<10,20,45,90>` (`~brieflyWash`) and expands vague checks. |
| `L3` | [labfill](https://github.com/yaniguan/labfill) | Expands `_VAGUE_PATTERNS` fail-closed coverage; scalar shorthand drift tracked by issue. |
| `L2` | [lab-ears](https://github.com/yaniguan/lab-ears) | Expands `_VAGUE_QUANTITY_PATTERNS` fail-closed coverage; scalar shorthand drift tracked by issue. |
| `L2` | [assayfold](https://github.com/yaniguan/assayfold) | Fixes `dry ice` vs wet `ice`, adds `warm`, `RT-PCR` exclusion, and 4-tier shear caps. |
| `L1` | [stepbot](https://github.com/yaniguan/stepbot) | Excludes `RT-PCR`/`RT enzyme` from `RT` temperature parsing and expands vague checks. |
| `L1` | [lab-hands](https://github.com/yaniguan/lab-hands) | Excludes `RT-PCR`/`RT enzyme` from `RT` temperature parsing and expands vague checks. |
| `L0` | [lab-feet](https://github.com/yaniguan/lab-feet) | Maps edge vibration regimes to `fuzzy-lexicon/v1` shear envelopes and 4-tier cargo compatibility. |
