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
- **Basalt: verify pack availability on Hugging Face, NOT just the backend docs.** Basalt's
  launcher model list is the **static `model_list`** in `build_basalt()` (`backends.py`), not a
  parsed docs table — `docs/models/index.md`'s first column is "Packs" so `parse_supported_models`
  can't read it. Basalt's own `docs/models/models.json` marks un-converted models `"pack": null`,
  but **that field goes stale**: a model can stay `"pack": null` in the docs while its `.basalt`
  pack is already published on HF (e.g. `jesdga/Qwen4-35B-A3B-Basalt` / `Qwen4-35B-A3B-NVFP4.basalt`,
  published 2026-12-04, while `models.json` still says `pack: null`). Before excluding a model for
  "no published pack", check HF directly:
  `https://huggingface.co/api/models/<repo>?blobs=false` → look at `siblings[].rfilename` for a
  `.basalt` file, and `https://huggingface.co/api/models?author=<org>&search=<name>` to find the
  repo. Only exclude from `model_list` when **no** published `.basalt` pack exists (those are
  convert-from-checkpoint-only, e.g. GLM-5.3-Flash); document the exclusion in `README.md`.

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

## 7b. Basalt — static `model_list` in `build_basalt()`

Basalt does **not** parse a docs table (its `docs/models/index.md` first column is "Packs", so
`parse_supported_models` returns nothing). Its ② / wizard model list is the **static `model_list`**
in `build_basalt()` (`src/llm_launcher/backends.py`). To add a Basalt model:

1. **Confirm the pack exists on HF** (see §0) and note the exact `.basalt` filename from
   `siblings[].rfilename`. One repo may hold several sizes (e.g. `jesdga/Gemma-4-Basalt` → 26B A4B /
   31B / 12B as three `model_list` entries with distinct `include` filenames).
2. Add an entry `{name, repo_id, include: [<pack filenames>]}`. `include` becomes the HF
   `allow_patterns` in the setup download flow, so it must name the `.basalt` file(s) exactly —
   this avoids pulling the whole ~1 TB / 57-file repo.
3. If the model needs a KV format not already offered, extend the `--kv` field's `choices`
   (defined in `build_basalt()` via `fld(...)`, **not** in the generated `fields/basalt.json` —
   GUI-only fields like `--kv` / `--max-context` live in `build_basalt()` and are not overwritten
   by `gen_fields`).
4. Update the `desc` string and `README.md` model list. Exclude convert-only models (no published
   pack) and say so in the README.
5. Tests: `tests/test_basalt_backend.py::test_supported_model_list_for_setup_wizard` asserts the
   repo ids and exact `include` filenames — extend it for the new model.

Note: a Basalt submodule bump can also change the **server CLI** (e.g. 0.6.0 removed `--parallel` /
`--slot-full-context`, added `--max-running` / `--kv-pool` / `--gpu-mode`). Regenerating
`fields/basalt.json` then picks up that drift, but reconciling GUI-exposed flags against a changed
CLI is a **separate** behavioral change — keep the model-list追従 focused and flag CLI drift to the
user rather than bundling it.

**Never expose `--kv-pool` in the GUI, and never write `"kv-pool"` into the generated config.**
ON is the upstream default and the only value every supported family takes: `off` is refused at
startup by hy4flash (`src/models/hy4flash/adapter.cpp`) and deepseek41, silently ignored by
qwen35 / qwen4exp, and always needs `--max-running >= 2`
(`src/program/cli/arguments.cpp`). `basalt_legacy_values()` therefore drops a stale `kv_pool` /
`slot_full_context` instead of mapping it, and
`tests/test_basalt_backend.py::test_generated_config_never_carries_kv_pool_words` proves it against
the real `serve/config.py`. The trap that caused this (2026-12-07, "no model passed its checks"):
`static/js/views/editor.js` `defaultsFor()` persists **every** bool field into `values` (as `false`),
and `basalt_config_for()`'s `enabled()` writes a JSON bool whenever the key exists — so any
`BooleanOptionalAction` flag added to `build_basalt()` ships a refused `false` the moment the editor
saves. Plain `store_true` bools are safe (`false` just omits the flag). Per-family `--kv` accepted
values and trained context limits are in `docs/models/index.md`; ③ now filters both by family
(`bsModelInfo()` in `setup.js`) because the engine rejects a mismatch at startup.

## 7c. Strata — expose EVERY family table the backend provides (② setup wizard)

Strata's ② wizard model list is **not** a static catalog and **not** a parsed docs table: it is
produced by `_DUMP_SNIPPET` in `src/llm_launcher/strata_setup.py`, a subprocess snippet that runs
in `setup_dir()` (the `terminal/` dir) with the launcher's venv python, imports the backend's
`setup` module, and reads its family tables. **The snippet is the single place that decides which
models the wizard offers.** A model the snippet does not enumerate is invisible to the user even
when the backend fully supports it — that was the Qwen4-35B-A3B / Ling-3.2-Air / hy4-GGUF gap
(0.2.27–0.2.28 bumps added `QWEN4_FAMILIES` / `LING32_FAMILIES` / `hy4_gguf` builds, the snippet
only walked `FAMILIES` / `PREVIEW` / `MULTI_FILE` / `HY4` / `INKLING`).

Explicit step — after any `module/strata` bump, diff the backend's family tables and make the
snippet cover them all:

1. **Enumerate every table.** In the backend `setup.py`, find all `*_FAMILIES` dicts and the
   `--family` argparse choices. The snippet must walk each one (currently: `FAMILIES` +
   `MODELS`, `PREVIEW_FAMILIES`, `MULTI_FILE_FAMILIES`, `HY4_FAMILIES`, `INKLING_FAMILIES`,
   `LING32_FAMILIES`, `QWEN4_FAMILIES`). A table the snippet skips = models the user can never
   pick.
2. **Respect the offered gates.** Call the backend's `*_offered()` functions
   (`hy4_offered` / `inkling_offered` / `ling32_offered` / `qwen4_offered`) and drop families
   they return False for — same as the backend's own interactive menu (a family only shows when
   its download sources are configured or its files are present).
3. **Compute format-aware sizes — never trust one `size_of` for a whole family.**
   - `.strata` native builds: `family.files_of(build, vision=True)` + `family.size_of(name)`.
   - hy4 GGUF builds: `hy4_gguf.download_gb(build, vision)` (the family `hy4_family.size_of`
     knows nothing about them → `None`, which broke the wizard's size display and the test).
   - qwen4 GGUF builds: `qwen4_family.size_of` returns `None` for GGUF names — use the same
     estimate the backend's install menu uses:
     `qwen4_fit.gguf_trunk_bytes(b) + qwen4_fit.gguf_ple_bytes(b) + qwen4_fit.GGUF_MMPROJ_BYTES`.
   - Set `format` ("strata" / "gguf") per model so the UI labels it right.
4. **Per-build contexts / multi-GPU when they differ inside one family.** hy4: `.strata` builds
   cap at 128K and support expert-parallel multi-GPU; GGUF builds have their own `CONTEXTS`
   (incl. 16K) and run on **one** card. qwen4: `.strata` builds cap at 524288, GGUF at 1048576
   (`qwen4_fit.contexts_for`); the installer ignores `multi` → `multi_gpu: False`. ling32:
   `ling32_family.CONTEXTS` (max 262144), `multi_gpu: False`. Set family-level defaults and
   per-model overrides.
5. **`rec_context` = the backend's `DEFAULT_CONTEXT`** (131072 for every current family), not a
   hand-tuned figure.

The UI (`static/setup.js` ② wizard) and `build_argv()` are generic — they read whatever the
snippet emits, so a newly-enumerated family renders and validates with no further edits. Verify
by running the snippet directly (fast; setup.py import is cheap):

```
.venv/bin/python -c "import sys,os,subprocess; sys.path.insert(0,'src'); \
from llm_launcher import strata_setup; \
subprocess.run([sys.executable,'-c',strata_setup._DUMP_SNIPPET], cwd='module/strata/terminal', \
env=dict(os.environ, PYTHONNOUSERSITE='1'))"
```

Every offered family / model must report a real `download_gb`, `format`, `contexts`, and
`rec_context`. Then update
`tests/test_strata_setup_wizard.py::test_build_argv_against_real_submodule` with the new
families' assertions (sizes > 0, contexts, `build_argv` accepts the family + model, every
assembled flag exists in the backend's argparse) — this test is the exposure gate.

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

`tests/test_strata_setup_wizard.py::test_build_argv_against_real_submodule` reads the live
`module/strata` table and asserts every offered model / family / context. It is the gate for
Strata model exposure (§S below): when a submodule bump changes the family tables, **fix this
test and the dump snippet together** so the new models are exposed with real sizes / contexts —
do not deselect it. (It previously failed on a hy4-GGUF `download_gb=None`; that gap is now
closed — see §S.)

## 9. Do not commit

Leave the working tree for the user to review and commit. Commit style on this repo is
conventional commits (`feat(setup): …`, `docs: …`); only commit when explicitly asked.

## Reference

`references/anchors.md` has the exact function names, line regions, and the Qwen4-35B-A3B
worked example to diff against.