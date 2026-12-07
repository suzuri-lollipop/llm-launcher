# Anchors and worked example

Exact launcher locations for a new-model wiring pass, with the Qwen4-35B-A3B (fork
`model_type qwen4_moe`) change as the reference diff. Line numbers drift — locate by the
function / string, not the number.

## `src/llm_launcher/static/setup.js`

### `ftModelInfo()` (~line 1525)

Returns `{ name, repo, ple, pleGiB, inkling, ernie, known }`. Family regexes are matched
against `src = name || repo` (the parsed `docs/models.md` name, falling back to the repo id).

Qwen4 example — the family regex was widened from `/qwen3\.8-flash-next/i` to cover both
qwen4 families, and a `pleGiB` size hint added:

```js
const qwen4 = /qwen4|qwen3\.8-flash/i.test(src);
// PLE テーブルの目安 (GiB): Qwen3.8-Flash-Next (47.7) / Qwen4-35B-A3B (19)。
const pleGiB = /qwen4-35b/i.test(src) ? 19 : (qwen4 ? 48 : 0);
return { name, repo, ple: qwen4, pleGiB,
         inkling: /inkling/i.test(src), ernie: /ernie/i.test(src), known: !!ent };
```

Rules:
- A model with a PLE table sets `ple: true`. Give it a `pleGiB` when its table size differs
  from the existing PLE family's, so the recommendation wording stays accurate.
- `known` stays `!!ent` (driven by the parsed table). `known=false` (hand-typed repo not in
  the table) must NOT narrow questions — keep the conservative "ask anyway" behaviour.
- Only delete a question for a family the backend **refuses** the feature for.

### Question gating (~line 2132)

```js
if (W.ftModel.known && !W.ftModel.ple) delete cfg.ple;
if (W.ftModel.inkling) { /* asks gpu_mode + kern */ }
if (W.ftModel.ernie)   { delete cfg.kv; delete cfg.tp; }
```

A new family that supports KV / TP / vision needs **no** `delete` — the questions stay.
ERNIE is the only family that deletes `kv` + `tp` (bf16-fixed KV, TP1-only).

### `cfRecommend()` freetoken-fork branch (~line 1656)

`rec.moe` (ernie → offload, else auto) and `rec.ple` (RAM ≥ 96 GiB → pinned, else disk).
The `ple` `why` text uses `model.pleGiB` when present:

```js
const pleNote = model && model.pleGiB ? `約${model.pleGiB}GiB` : "約48GiB";
rec.ple = (hw.ramGiB || 0) >= 96
  ? { v: "pinned", why: `RAM ${Math.round(hw.ramGiB)}GB に余裕 — ${pleNote}のテーブルをRAMへ一括ロードして取得を高速化` }
  : { v: "disk",   why: `エンジン既定 — ${pleNote}のテーブルを必要時にチェックポイントから読み、RAM/VRAMを節約` };
```

### `RUNCFG` PLE hint (~line 1815)

The `ple: { key: "ple_backend", … hint: … }` string names the PLE families and their table
sizes. Update it when a family is added (Qwen4 example names both `Qwen3.8-Flash-Next 約48GiB /
Qwen4-35B-A3B 約19GiB`).

## `src/llm_launcher/coding.py` (~line 1186)

```python
THINKING_NAME_RE = re.compile(r"qwen[34]|deepseek[-_]?r1|…|inkling|gpt[-_]?oss", re.I)
QWEN_THINKING_RE = re.compile(r"qwen[34]", re.I)
```

Qwen4 example: `qwen3` → `qwen[34]` in both. The server's `/v1/models`
`supported_reasoning_efforts` is authoritative when present; these regexes are the fallback.
Verify with a quick match check before committing.

## `src/llm_launcher/calibrate.py`

- `_ft_phase_a_spec()` (~line 902): default fall-through is `"mtp"`. Special-case only
  `ernie5_5_moe` → `none` and `inkling2_loop` / `cur == "dspark"` → `dspark`. A model with a
  servable MTP head (qwen4_moe) needs no change.
- `FREETOKEN_MTP_WIRING` comment (~line 157): lists the MTP-bearing families
  (qwen4_exp / qwen4_moe). Update the comment if the set changed.

## `src/llm_launcher/backends.py`

- `parse_supported_models` / `supported_models` (~line 1156): parse the backend's
  `model_list_doc` (`docs/models.md`) live. **No static catalog** for freetoken-fork — a new
  row in the clone's table is what makes the model appear in ②.
- `freetoken_yarn_override` (~line 1240): adds `--hf-overrides` YaRN when per-user ctx exceeds
  the checkpoint's trained `max_position_embeddings`. A model trained at the wizard's max
  context (e.g. Qwen4 at 1M) never triggers it — no change, just a regression test.

## `src/llm_launcher/models.py`

`scan_data_models` lists `data/Freetoken-data/models/<org>--<name>`; `group_gguf_splits`
groups `-00001-of-0000N` GGUF parts; `gguf_sidecar_kind` excludes `mtp-*` / `mmproj-*`
sidecars. Generic — verify the new model's dirs classify right, usually no edit.

## Tests

| File | What to touch |
|---|---|
| `tests/test_setup_recommend.py` | `test_ft_model_info_family_detection` (add repo ids + flag asserts); PLE placement recommendation test (`pleGiB` wording) |
| `tests/test_setup_order.py` | literal-string assertions in `WIZARD_JS` for the new family's gating — keep asserted strings intact or update them |
| `tests/test_freetoken_rope_extension.py` | YaRN regression: no override at/below trained ctx; override above |
| `tests/test_freetoken_supported_models.py` | assert new repo ids parse from the fork `docs/models.md` |
| `tests/test_coding_bench.py` | thinking-regex change (if any) |

The node harness in `test_setup_recommend.py` (`_run`, kinds `ftmodel` / `cfrec`) runs
`setup.js` functions through node — a new `ftModelInfo` field must be returned by the
function for the test to see it.

## Docs

- `README.md`: the FreeToken / fork support paragraph (follow `**Inkling-2-Mini 対応**` /
  `**ERNIE-5.5-Flash-Preview 対応**` / `**Qwen4-35B-A3B 対応**`).
- `module/fork/README.md`: the freetoken per-model section (`**Inkling-2-Mini**:` etc.).

## Strata exposure gate — `_DUMP_SNIPPET` + the real-submodule test

`tests/test_strata_setup_wizard.py::test_build_argv_against_real_submodule` reads the live
`module/strata` table via `_DUMP_SNIPPET` (`src/llm_launcher/strata_setup.py`) and asserts every
offered family / model / context. It is the gate for Strata model exposure: when a submodule bump
changes the family tables, fix the snippet and the test **together** so the new models appear with
real sizes / contexts — do not deselect it. (It previously failed on a hy4-GGUF `download_gb=None`
because the snippet read sizes only from `hy4_family`; the snippet is now format-aware —
`hy4_gguf.download_gb` for hy4 GGUF, `qwen4_fit.gguf_trunk_bytes + gguf_ple_bytes +
GGUF_MMPROJ_BYTES` for qwen4 GGUF — and enumerates `LING32_FAMILIES` / `QWEN4_FAMILIES` with the
`*_offered()` gates.) See SKILL.md §7c for the full explicit step.