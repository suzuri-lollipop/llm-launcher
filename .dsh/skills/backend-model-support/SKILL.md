---
name: backend-model-support
description: Use when a local LLM backend (FreeToken fork, FreeToken, Strata, Maya, Basalt, vLLM, SGLang, llama.cpp) gains support for a new model — or when the user asks to add, wire up, or "対応" a model on the llm-launcher side (setup wizard, model management, docs, tests) after the backend clone already supports it. Covers detecting the model family, the setup-wizard question flow, PLE / KV / TP / speculative / YaRN handling, the fields table, and the test + doc updates.
whenToUse: A backend clone (module/fork/freetoken etc.) already supports a new model and the llm-launcher UI, model list, docs, and tests need to catch up; or the user names a model and asks to set it up / wire it into the launcher.
---

# Backend model support (launcher side)

The backend clone is the source of truth for what a model *can* do; this skill wires the
launcher to expose it. **Never edit the backend clone** (`module/fork/freetoken`,
`module/strata`, …) — the user owns that. Only touch launcher files:
`src/llm_launcher/**`, `tests/**`, `README.md`, `module/fork/README.md`.

## 0. Establish facts before editing

Read the backend's own docs first — they state the model's real capabilities and are the
authority for every launcher decision below:

- FreeToken fork: `module/fork/freetoken/docs/models.md` (known-good table + per-model
  notes) and `docs/cli.md`. The model list in the launcher UI is **parsed live** from this
  table (`parse_supported_models` in `backends.py`), so a new row there is what makes the
  model appear in ② — there is no static catalog to edit for freetoken-fork.
- Confirm the model's `model_type` / architecture from the checkpoint `config.json`
  (`data/Freetoken-data/models/<org>--<name>/…/config.json` or the HF snapshot).

Collect these per model — each drives a launcher decision:

| Fact | Where it comes from | Launcher decision it drives |
|---|---|---|
| `model_type` | checkpoint `config.json` | family detection, calibration spec mode |
| PLE table? size (GiB) | backend notes / `weight.py` | whether ③ asks the PLE question + the size hint |
| trained context (`max_position_embeddings`) | `config.json` | YaRN auto-override threshold |
| TP supported? | backend notes / register | whether ③ asks GPU 分割 |
| KV quantization (fp8/int8 vs bf16-fixed)? | backend notes | whether ③ asks KV 形式 |
| speculative (mtp / dspark / dflash)? | backend notes / register | calibration spec mode |
| vision tower? | backend notes / register | whether ③ asks 画像入力 |

## 1. Family detection — `static/setup.js` → `ftModelInfo()`

`ftModelInfo(dlReq, job, mdList, modelPath, localList)` returns a family flag object used
to gate the ③ wizard questions. Add the new family here:

- Extend the family regex(es) so the model's repo id / name is detected. Keep families
  mutually exclusive where the backend treats them differently (e.g. `inkling`, `ernie`).
- If the model carries a PLE table, set `ple: true` (and a `pleGiB` size hint if the table
  size differs from the existing PLE family's — see `references/anchors.md`).
- The `known: !!ent` flag stays driven by the parsed `docs/models.md` table.

Question gating lives just below in the wizard build: `if (W.ftModel.known && !W.ftModel.ple)
delete cfg.ple;` and the family-specific `delete cfg.kv; delete cfg.tp;` branches. Only a
model the backend **refuses** (e.g. ERNIE bf16-fixed KV, TP1-only) should have its question
deleted; a model that supports the feature keeps the question.

## 2. Recommendation wording — `static/setup.js` → `cfRecommend()`

The `freetoken-fork` branch of `cfRecommend` builds `rec.moe` and `rec.ple`. If the new
model's PLE table size differs from the existing one, make the `why` text model-aware
(via `model.pleGiB`) rather than hard-coding a single GiB figure. Also update the `ple`
hint string in the `RUNCFG` definition to name both families' table sizes.

## 3. Fields table — regenerate, do not hand-edit

```
.venv/bin/python -m llm_launcher.gen_fields --only freetoken-fork
```

This re-parses the backend's argparse into `src/llm_launcher/fields/freetoken-fork.json`.
A new model usually adds **no new flags** (it reuses existing ones), so the diff should be
empty or only pick up unrelated drift the backend already had. Review the diff; if it
contains a genuinely new flag the model needs, that flag must already exist in the backend
CLI — the generator reads the real CLI, it does not invent flags. GUI-only knobs
(`--` 始まり以外の key) are carried over automatically.

## 4. Calibration spec mode — `calibrate.py`

`_ft_phase_a_spec()` maps a checkpoint `model_type` to the speculative mode calibrated in
auto phase A. The default fall-through is `"mtp"`; only families the backend refuses
speculative decoding for (or that use a different drafter) get special-cased
(`ernie5_5_moe` → `none`, `inkling2_loop` → `dspark`). A new model with a servable MTP head
needs **no change** — it falls through to `mtp`. Update the `FREETOKEN_MTP_WIRING` comment
if the set of MTP-bearing families changed.

## 5. Thinking / reasoning detection — `coding.py`

If the model is a thinking-capable Qwen (or another family in
`THINKING_NAME_RE` / `QWEN_THINKING_RE`), extend those regexes. The server's
`/v1/models` `supported_reasoning_efforts` is authoritative when present; the name regex
is the fallback for when it is not. Verify the new name matches with a quick Python check.

## 6. Model scan — `models.py`

`scan_data_models` lists `data/Freetoken-data/models/<org>--<name>`. Verify the new
model's directories scan correctly (weights present, GGUF split grouping via
`group_gguf_splits`, sidecar exclusion). Usually no code change — the scanner is generic —
but confirm the GGUF split files and any `mtp-*` / `mmproj-*` sidecars are classified right.

## 7. Docs

Add a per-model paragraph following the existing pattern (Inkling / ERNIE / Flash-Next):

- `README.md` — the FreeToken / fork support paragraph (near the `**Inkling-2-Mini 対応**` /
  `**ERNIE-5.5-Flash-Preview 対応**` / `**Qwen4-35B-A3B 対応**` text).
- `module/fork/README.md` — the freetoken per-model section (`**Inkling-2-Mini**:` etc.).

State: architecture, PLE table size, TP / KV / speculative support, context ceiling and
whether YaRN is needed, and any GGUF layout quirk.

## 8. Tests

Update or add, mirroring the existing cases:

- `tests/test_setup_recommend.py` — `test_ft_model_info_family_detection` (add the new
  family's repo ids + flag assertions) and the PLE placement recommendation test.
- `tests/test_setup_order.py` — a literal-string assertion test for the new family's
  question gating (these assert exact strings in `WIZARD_JS`, so any setup.js edit must
  keep asserted strings intact or update them).
- `tests/test_freetoken_rope_extension.py` — a YaRN regression case for the model's trained
  context (no override at/below trained; override above).
- `tests/test_freetoken_supported_models.py` — assert the new repo ids parse from the fork
  `docs/models.md`.
- `tests/test_coding_bench.py` — if the thinking regex changed.

Run the focused set, then the full suite:

```
.venv/bin/python -m pytest tests/test_setup_recommend.py tests/test_setup_order.py \
  tests/test_freetoken_rope_extension.py tests/test_freetoken_supported_models.py \
  tests/test_coding_bench.py tests/test_calibrate.py -q
.venv/bin/python -m pytest tests/ -q
```

A pre-existing failure in `tests/test_strata_setup_wizard.py::test_build_argv_against_real_submodule`
(strata submodule bumped past what the test expects) is unrelated — deselect it, do not fix it.

## 9. Do not commit

Leave the working tree for the user to review and commit. Commit style on this repo is
conventional commits (`feat(setup): …`, `docs: …`); only commit when explicitly asked.

## Reference

`references/anchors.md` has the exact function names, line regions, and the Qwen4-35B-A3B
worked example to diff against.