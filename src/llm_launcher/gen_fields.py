#!/usr/bin/env python3
"""バックエンド submodule の実ソースから起動引数の正表 (flag -> 型/choices/既定値) を生成する。

生成先: src/llm_launcher/fields/<backend>.json
  { "<canonical-flag>": {"type","choices","default","help","aliases":[...]} }
backends.py は UI 用のラベル/セクションだけを管理し、選択肢・既定値は必ずこの正表から引く。
submodule を更新したら `python -m llm_launcher.gen_fields` で再生成する
(`--only freetoken-fork` で単一バックエンドだけ再生成可)。
"""
from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2] if "__file__" in dir() else Path.cwd()


def _repo(root: Path, mod: str) -> Path:
    return root / "module" / mod


def _fork_dir(root: Path, name: str) -> Path | None:
    """module/fork/ 配下の実ディレクトリ (大小文字無視: git clone 既定の Strata / FreeToken 表記でも探す)。"""
    base = root / "module" / "fork"
    if (base / name).is_dir():
        return base / name
    try:
        for p in sorted(base.iterdir()):
            if p.is_dir() and p.name.lower() == name.lower():
                return p
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- FreeToken
def gen_freetoken(root: Path, mod: str = "freetoken") -> dict[str, Any]:
    from .util_ast import collect_dataclass_defaults, collect_module_constants
    base = _repo(root, mod) / "python/freetoken"
    args_py = base / "server/args.py"
    src = args_py.read_text()
    tree = ast.parse(src)
    defaults = collect_dataclass_defaults(
        glob.glob(str(base / "**/*.py"), recursive=True),
        ("ServerArgs", "EngineConfig", "SchedulerConfig"),
    )
    consts: dict[str, Any] = {}
    for cf in glob.glob(str(base / "**/*.py"), recursive=True):
        try:
            consts.update(collect_module_constants(cf))
        except SyntaxError:
            pass

    def resolve(expr: str) -> Any:
        expr = expr.strip()
        m = re.match(r"(?:ServerArgs|EngineConfig|SchedulerConfig)\.(\w+)", expr)
        if m:
            v = defaults.get(m.group(1))
            return _literal(v)
        return _literal(expr)

    out: dict[str, Any] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"):
            continue
        flags = [a.value for a in node.args if isinstance(a, ast.Constant) and a.value.startswith("-")]
        if not flags:
            continue
        kw = {k.arg: k for k in node.keywords}
        prim = min(flags, key=len)  # 最長でなく主 (--model-path) は最初の positional 相当
        prim = next((f for f in flags if f.startswith("--")), flags[0])
        spec: dict[str, Any] = {"aliases": [f for f in flags if f != prim]}
        if "type" in kw:
            t = ast.unparse(kw["type"].value)
            spec["type"] = {"int": "int", "float": "float", "str": "str", "bool": "bool"}.get(t, "str")
        if "action" in kw and "store_true" in ast.unparse(kw["action"].value):
            spec["type"] = "bool"
        if "choices" in kw:
            spec["choices"] = _choices(kw["choices"].value, defaults, consts)
        if "default" in kw:
            spec["default"] = resolve(ast.unparse(kw["default"].value))
        if "help" in kw and isinstance(kw["help"].value, ast.Constant) and isinstance(kw["help"].value.value, str):
            spec["help"] = kw["help"].value.value[:200]
        out[prim] = spec
    return out


# ------------------------------------------------------------------- SGLang
def gen_sglang(root: Path) -> dict[str, Any]:
    from .util_ast import collect_module_constants
    base = _repo(root, "sglang") / "python/sglang/srt"
    fields_glob = glob.glob(str(base / "arg_groups/fields/*.py"))
    consts: dict[str, Any] = {}
    # 定数は fields 群 + server_args.py + arg_groups/*.py を横断解決 (choices=list 参照用)
    const_files = [str(base / "server_args.py")] + glob.glob(str(base / "arg_groups/*.py")) + fields_glob
    for f in const_files:
        try:
            consts.update(collect_module_constants(f))
        except SyntaxError:
            pass
    # 追加: 型アノテーション Literal[...] の choices も拾う
    for f in const_files:
        try:
            text = Path(f).read_text()
        except OSError:
            continue
        for m in re.finditer(r'^(\w+)\s*(?::\s*type)?\s*=\s*Literal\[([^\]]+)\]', text, re.M):
            vals = re.findall(r'"([^"]+)"', m.group(2))
            if vals:
                consts.setdefault(m.group(1), vals)
    out: dict[str, Any] = {}
    for f in fields_glob:
        src = Path(f).read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if not isinstance(node, ast.AnnAssign) or not isinstance(node.target, ast.Name):
                continue
            name = node.target.id
            if name.startswith("_"):
                continue
            ann = ast.unparse(node.annotation)
            m = re.search(r"A\[\s*(.+)", ann, re.S)
            if not m:
                continue
            body = m.group(1)
            spec: dict[str, Any] = {}
            spec["type"] = _sg_type(body)
            al = re.search(r'aliases=\[([^\]]*)\]', body)
            if al:
                spec["aliases"] = [x.strip().strip('"\'') for x in al.group(1).split(",") if x.strip()]
            ch = re.search(r'choices=\[?([^\]\]]+)', body)
            if ch:
                spec["choices"] = _resolve_choices(ch.group(1), consts)
            if node.value is not None:
                spec["default"] = _literal(ast.unparse(node.value))
            hp = re.search(r'(?:Arg\(\s*)?help="([^"]+)"', body)
            if hp:
                spec["help"] = hp.group(1)[:200]
            flag = f"--{name.replace('_','-')}"
            out[flag] = spec
    return out


def _sg_type(body: str) -> str:
    head = body.split(",", 1)[0].strip()
    if head.startswith("bool"):
        return "bool"
    if head.startswith("int"):
        return "int"
    if head.startswith("float"):
        return "float"
    return "str"


def _resolve_choices(s: str, consts: dict) -> list[str]:
    s = s.strip()
    if s[0] in "[(":
        end = 0
        depth = 0
        for i, c in enumerate(s):
            if c in "[(":
                depth += 1
            elif c in "])":
                depth -= 1
                if depth == 0:
                    end = i
                    break
        inner = s[1:end]
        return re.findall(r'"([^"]+)"', inner)
    # 定数名参照
    km = re.match(r"(\w+)", s)
    if not km:
        return []
    v = consts.get(km.group(1))
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    return []


# --------------------------------------------------------------------- vLLM
def gen_vllm(root: Path) -> dict[str, Any]:
    from .util_ast import literal_choices
    base = _repo(root, "vllm") / "vllm"
    out: dict[str, Any] = {}

    def note(flag, **spec):
        out.setdefault(flag, {}).update({k: v for k, v in spec.items() if v is not None})

    # tool parsers
    tp = (base / "tool_parsers/__init__.py").read_text()
    i = tp.find("_TOOL_PARSERS_TO_REGISTER")
    keys = re.findall(r'^\s{4}"([^"]+)":', tp[i:tp.find("\n}", i)], re.M)
    note("--tool-call-parser", choices=keys, type="str")
    # reasoning parsers
    rp = (base / "reasoning/__init__.py").read_text()
    i = rp.find("_REASONING_PARSERS_TO_REGISTER")
    keys = re.findall(r'^\s{4}"([^"]+)":', rp[i:rp.find("\n}", i)], re.M)
    note("--reasoning-parser", choices=keys, type="str")
    # quantization / load format / dtype / kv cache dtype literals
    q = literal_choices(base / "model_executor/layers/quantization/__init__.py", "QuantizationMethods")
    note("--quantization", choices=q, type="str")
    l = literal_choices(base / "model_executor/model_loader/__init__.py", "LoadFormats")
    note("--load-format", choices=l, type="str", default="auto")
    d = literal_choices(base / "config/model.py", "ModelDType")
    note("--dtype", choices=d, type="str", default="auto")
    c = literal_choices(base / "config/cache.py", "CacheDType")
    note("--kv-cache-dtype", choices=c, type="str", default="auto")
    # 純粋な数値/ブール系は add_argument の存在確認だけ (既定値は help 側)
    au = (base / "engine/arg_utils.py").read_text()
    for flag in ["--tensor-parallel-size", "--pipeline-parallel-size", "--data-parallel-size",
                 "--gpu-memory-utilization", "--max-model-len", "--block-size", "--max-num-seqs",
                 "--max-num-batched-tokens", "--cpu-offload-gb", "--seed", "--download-dir",
                 "--tokenizer", "--served-model-name", "--revision", "--chat-template",
                 "--enable-expert-parallel", "--trust-remote-code", "--enforce-eager",
                 "--enable-prefix-caching", "--enable-chunked-prefill", "--disable-log-stats",
                 "--enable-lora", "--max-loras", "--max-lora-rank", "--max-logprobs",
                 "--generation-config", "--distributed-executor-backend", "--swap-space"]:
        if f'"{flag}"' in au or f"'{flag}'" in au:
            note(flag)
    # vLLM は entrypoints/launchers/cli_args.py から entrypoints/common/cli_args.py へ移動した
    _cli_args = base / "entrypoints/common/cli_args.py"
    if not _cli_args.is_file():
        _cli_args = base / "entrypoints/launchers/cli_args.py"
    fe = _cli_args.read_text()
    for flag in ["--api-key", "--enable-auto-tool-choice", "--host", "--port", "--root-path",
                 "--uvicorn-log-level", "--disable-uvicorn-access-log", "--disable-fastapi-docs",
                 "--allow-credentials", "--chat-template-content-format", "--enable-prompt-tokens-details"]:
        if f'"{flag}"' in fe or f'--{flag.lstrip("-").replace("-","_")}' in fe or flag.lstrip("-").replace("-","_") in fe:
            note(flag)
    note("--host", default="0.0.0.0")
    note("--port", type="int", default="8000")
    note("--gpu-memory-utilization", type="float", default="0.9")
    note("--tensor-parallel-size", type="int", default="1")
    note("--enable-auto-tool-choice", type="bool")
    note("--trust-remote-code", type="bool")
    note("--enable-prefix-caching", type="bool")
    note("--enable-chunked-prefill", type="bool")
    note("--enforce-eager", type="bool")
    note("--enable-expert-parallel", type="bool")
    note("--disable-log-stats", type="bool")
    note("--enable-lora", type="bool")
    note("--disable-uvicorn-access-log", type="bool")
    note("--disable-fastapi-docs", type="bool")
    note("--allow-credentials", type="bool")
    return out


# ------------------------------------------------------------------ llama.cpp
def gen_llamacpp(root: Path) -> dict[str, Any]:
    src = (_repo(root, "llama.cpp") / "common/arg.cpp").read_text()
    out: dict[str, Any] = {}
    pat = re.compile(
        r'\{\s*"((?:--|-)\w[\w\-.]*(?:",\s*"(?:--|-)[\w\-.]+)*)"\s*\}\s*,\s*"([^"]*)"'
        r'(?:\s*,\s*"((?:[^"\\]|\\.)*))?')
    for m in pat.finditer(src):
        # group(1) は外側の引用符を除いた "--a", "--b" 連なり
        flags = re.split(r'"\s*,\s*"', m.group(1))
        if not flags:
            continue
        prim = next((f for f in flags if f.startswith("--")), flags[0])
        second, third = m.group(2), (m.group(3) or "")
        # METAVAR 判定: 短い大文字系 or 選択肢括弧。でなければ help (bool)
        is_metavar = bool(second) and len(second) <= 30 and (
            re.fullmatch(r"[A-Za-z0-9_,.%|\[\]/<>()+\-*=?\- ]+", second)
            and (second == second.upper() or "|" in second or second[0] == "["))
        if is_metavar:
            metavar = second
            helptxt = third
        else:
            metavar = ""
            helptxt = second or third
        spec: dict[str, Any] = {"aliases": [f for f in flags if f != prim]}
        low_help = helptxt.lower()
        if metavar:
            spec["metavar"] = metavar
            spec["type"] = "int" if metavar in ("N", "SECS", "SIZE", "MN", "MW", "TICKS") else \
                           "float" if metavar == "F" else "str"
            om = re.findall(r"\[([\w|.-]+)\]", metavar + " " + helptxt[:200])
            for o in om:
                if "|" in o:
                    spec["type"] = "select"
                    spec["choices"] = sorted(set(o.split("|")))
                    break
            if "on|off|auto" in low_help or "auto|on|off" in low_help:
                spec["type"] = "select"
                spec["choices"] = ["auto", "on", "off"]
        else:
            spec["type"] = "bool"
        dm = re.search(r"default: ([\w.%-]+)", helptxt)
        if dm:
            spec["default"] = dm.group(1)
        if helptxt:
            spec["help"] = helptxt[:200]
        # 同一 flag の追記定義はマージ
        prev = out.get(prim, {})
        merged = {**prev, **{k: v for k, v in spec.items() if v not in (None, [], "")}}
        out[prim] = merged
    return out


# --------------------------------------------------------------------- Strata
def _argparse_table(src: str) -> dict[str, Any]:
    """Python argparse ソース (AST) から add_argument を正表化するのが共通手順。"""
    tree = ast.parse(src)
    out: dict[str, Any] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"):
            continue
        flags = [a.value for a in node.args
                 if isinstance(a, ast.Constant) and isinstance(a.value, str)
                 and a.value.startswith("-")]
        if not flags:
            continue
        kw = {k.arg: k for k in node.keywords}
        prim = next((f for f in flags if f.startswith("--")), flags[0])
        spec: dict[str, Any] = {"aliases": [f for f in flags if f != prim]}
        if "action" in kw:
            act = ast.unparse(kw["action"].value)
            if "store_true" in act or "store_false" in act:
                spec["type"] = "bool"
            elif "append" in act:
                spec["type"] = "str"
        if "type" in kw:
            t = ast.unparse(kw["type"].value)
            spec["type"] = {"int": "int", "float": "float", "str": "str", "bool": "bool"}.get(t, "str")
        if "action" not in kw and "type" not in kw:
            spec["type"] = "str"
        if "choices" in kw:
            ch = _choices(kw["choices"].value, {})
            if ch:
                spec["choices"] = ch
        if "metavar" in kw:
            spec["metavar"] = ast.unparse(kw["metavar"].value).strip("'\"")
        if "default" in kw and isinstance(kw["default"].value, ast.Constant) \
                and kw["default"].value.value is not None:
            # default=None (未指定なら config 側で決まる) や os.environ.get(...) 等の動的既定は
            # 「既定値なし」扱い — 実行時に決まる値を UI にプリフィルしない
            spec["default"] = _literal(ast.unparse(kw["default"].value))
        if "help" in kw and isinstance(kw["help"].value, ast.Constant) and isinstance(kw["help"].value.value, str):
            spec["help"] = kw["help"].value.value[:200]
        out[prim] = spec
    return out


def gen_strata(root: Path, sub: str = "strata") -> dict[str, Any]:
    """Strata の CLI は serve/server.py の argparse が全て。

    エンジン本体の引数 (--native / --max-context / --mtp ...) は CLI ではなく
    setup.py が書く strata-<model>.json の "args" 配列に入るため、ここでは
    サーバープロセス自体の起動フラグだけを正表化する。
    sub: "strata" (upstream submodule) またはフォーク clone の実パス ("fork/strata", "fork/Strata" など)。
    0.2.16+ は serve が terminal/ 配下 (strata_setup.setup_dir が解決)。
    """
    from . import strata_setup
    src = (strata_setup.setup_dir(_repo(root, sub)) / "serve" / "server.py").read_text()
    return _argparse_table(src)


# -------------------------------------------------------------------- Basalt
_BASALT_SERVER_TYPES = {"int": "int", "float": "float", "sampling": "float"}
# sampling 型のうち整数で読むキー (serve/config.py SAMPLING_KEYS の convert=int)
_BASALT_SAMPLING_INTS = frozenset({"top-k", "penalty-last-n", "seed"})


def _gen_basalt_flags_toml(path: Path) -> dict[str, Any]:
    """Basalt 0.8+ は data/flags.toml の [server] 節がサーバー CLI の正 (build_parser は
    この表をループで add_argument するだけなので AST からは拾えない)。

    表の facts → 正表: action switch / on-off は bool (on-off は --no-<name> 形も受ける)、
    append / optional / 型なしは str、int / float / sampling は数値。hidden (--engine-bin) は落とす。
    """
    import tomllib
    with open(path, "rb") as fh:
        server = tomllib.load(fh).get("server", {})
    out: dict[str, Any] = {}
    for key, entry in server.items():
        flag = entry.get("flag", {}) if isinstance(entry, dict) else {}
        if flag.get("hidden") or key == "engine-bin":
            continue
        spec: dict[str, Any] = {"aliases": []}
        action = flag.get("action")
        ftype = flag.get("type")
        if action in ("switch", "on-off"):
            spec["type"] = "bool"
        elif ftype == "sampling":
            spec["type"] = "int" if key in _BASALT_SAMPLING_INTS else "float"
        else:
            spec["type"] = _BASALT_SERVER_TYPES.get(str(ftype or ""), "str")
        if flag.get("choices"):
            spec["choices"] = [str(c) for c in flag["choices"]]
        if flag.get("value"):
            spec["metavar"] = str(flag["value"])
        default = flag.get("default")
        if default is not None and not (isinstance(default, str) and default.startswith("{root}/")):
            spec["default"] = default
        if flag.get("scope"):
            spec["scope"] = flag["scope"]
        help_txt = entry.get("help")
        if isinstance(help_txt, str):
            spec["help"] = help_txt.replace("{max}", str(flag.get("max")))[:200]
        out[f"--{key}"] = spec
    return out


def gen_basalt(root: Path) -> dict[str, Any]:
    """Basalt のサーバー CLI の正表。

    0.8+ (data/flags.toml あり): [server] 節が build_parser の唯一の出し元なのでそこから読む。
    0.7 以前: serve/config.py の build_parser (Strata 系フォーク) を AST で読む。

    モデル本体の構成 (pack・コンテキスト長・expert 階層) は basalt_config.json の
    "models" / "engine" 側に入るため、ここではサーバープロセス自体の起動フラグだけを
    正表化する。--temperature 系は build_parser 内のループ生成 (f"--{key}") なので
    AST から拾えず、同一ソースの静的タプル (key, text) に従ってここで補う。
    --engine-bin は `basalt serve` ラッパが自分向けに付ける内部フラグなので落とす。
    """
    toml_path = _repo(root, "basalt") / "data" / "flags.toml"
    if toml_path.is_file():
        return _gen_basalt_flags_toml(toml_path)
    src = (_repo(root, "basalt") / "serve" / "config.py").read_text()
    table = _argparse_table(src)
    table.pop("--engine-bin", None)
    for key, text in (
            ("temperature", "0 = greedy; higher is more random"),
            ("thinking-temperature", "temperature for the thinking phase; the answer runs at temperature (0 = greedy)"),
            ("top-p", "nucleus cutoff, 0 < value <= 1 (1 = off)"),
            ("top-k", "keep the K likeliest tokens (0 = off: every token)"),
            ("min-p", "drop tokens less likely than this times the likeliest, 0..1 (0 = off)"),
            ("presence-penalty", "flat penalty on a token seen in the window"),
            ("frequency-penalty", "penalty growing with how often a token was seen"),
            ("repetition-penalty", "multiplicative penalty on seen tokens, > 0 (1 = off)"),
            ("penalty-last-n", "the window the penalties look back over, in tokens (at most 4096)"),
            ("seed", "fix the random draw, an integer")):
        table[f"--{key}"] = {
            "aliases": [],
            "type": "int" if key in ("top-k", "penalty-last-n", "seed") else "float",
            "help": f"default {key.replace('-', '_')} for requests that leave it out: {text}"}
    return table


# ---------------------------------------------------------------------- Maya
def gen_maya(root: Path) -> dict[str, Any]:
    """Project Maya の CLI は maya.py (セットアップ+起動ラッパ) の argparse が全て。

    モデル本体の設定 (コンテキスト長・expert 設定など) は setup が書く
    maya-<model>.json の "args"/"env" に入るため、ここでは maya.py が起動時に
    受け付けるフラグだけを正表化する (--setup/--model 等のセットアップ系は
    GUI に出さないが、正表自体には含まれる)。
    """
    src = (_repo(root, "maya") / "maya.py").read_text()
    return _argparse_table(src)


# ---------------------------------------------------------------- llm-server
def gen_llm_server(root: Path) -> dict[str, Any]:
    """llm-server (Rust + clap) の CLI は crates/server/src/main.rs の struct Args が全て。"""
    src = (_repo(root, "llm-server") / "crates" / "server" / "src" / "main.rs").read_text()
    m = re.search(r"struct\s+Args\s*\{(.*?)\n\}", src, re.S)
    if not m:
        return {}
    body = m.group(1)
    out: dict[str, Any] = {}
    docs: list[str] = []
    attr_buf: list[str] = []
    in_attr = False
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("//") and not line.startswith("///"):
            continue
        if line.startswith("///"):
            docs.append(line[3:].strip())
            continue
        if line.startswith("#[arg(") or in_attr:
            attr_buf.append(line)
            in_attr = not line.endswith(")]")
            continue
        fm = re.match(r"^(?:pub\s+)?(\w+)\s*:\s*([^,]+),?$", line)
        if not fm:
            docs.clear()
            attr_buf.clear()
            continue
        name, raw_ty = fm.group(1), fm.group(2).strip()
        attr = " ".join(attr_buf)
        attr_buf.clear()
        help_txt = " ".join(docs).strip()
        docs.clear()
        if "long" not in attr:
            continue
        lm = re.search(r'long\s*=\s*"([^"]+)"', attr)
        flag = f"--{lm.group(1) if lm else name.replace('_', '-')}"
        inner_ty = re.sub(r"^Option<\s*(.+?)\s*>$", r"\1", raw_ty).strip()
        if inner_ty == "bool":
            ftype = "bool"
        elif inner_ty in ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize"):
            ftype = "int"
        elif inner_ty in ("f32", "f64"):
            ftype = "float"
        else:
            ftype = "str"
        spec: dict[str, Any] = {"aliases": [], "type": ftype}
        dvs = re.search(r'default_value\s*=\s*"([^"]*)"', attr)
        dvt = re.search(r'default_value_t\s*=\s*([^,)]+)', attr)
        if dvs:
            spec["default"] = dvs.group(1)
        elif dvt:
            val = dvt.group(1).strip()
            if ftype == "bool":
                spec["default"] = val == "true"
            elif ftype == "int":
                try:
                    spec["default"] = int(val)
                except ValueError:
                    spec["default"] = val
            elif ftype == "float":
                try:
                    spec["default"] = float(val)
                except ValueError:
                    spec["default"] = val
            else:
                spec["default"] = val.strip('"')
        if help_txt:
            spec["help"] = help_txt[:200]
        out[flag] = spec
    return out


def _literal(s: Any) -> Any:
    if s is None:
        return None
    if isinstance(s, str):
        s = s.strip()
        try:
            return json.loads(s) if s[0] in "['\"0123456789-" or s in ("true", "false", "True", "False", "None") else s.strip("'\"")
        except Exception:
            return s.strip("'\"")
    return s


def _choices(node: ast.AST, defaults: dict, consts: dict | None = None) -> list[str]:
    consts = consts or {}
    result: list[str] = []
    if isinstance(node, ast.Tuple):
        # choices=("measure", "on", "off", ...) のタプル形 (Maya v1.1.70 の --drafting 等)
        return [e.value for e in node.elts
                if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    if isinstance(node, ast.List):
        for e in node.elts:
            if isinstance(e, ast.Constant) and isinstance(e.value, str):
                result.append(e.value)
            elif isinstance(e, ast.Starred):
                src: list[str] = []
                inner = e.value
                gen = (inner.generators[0]
                       if isinstance(inner, ast.GeneratorExp) and len(inner.generators) == 1
                       else None)
                if gen is not None and isinstance(gen.iter, ast.Name) and gen.iter.id in consts:
                    # *(name for name in REGISTRY if name != X.name): レジストリ列を展開し除外フィルタを適用
                    src = [str(x) for x in consts[gen.iter.id]]
                    for cond in gen.ifs:
                        if not (isinstance(cond, ast.Compare) and len(cond.ops) == 1
                                and isinstance(cond.ops[0], ast.NotEq)
                                and isinstance(cond.left, ast.Name)
                                and isinstance(gen.target, ast.Name)
                                and cond.left.id == gen.target.id):
                            continue
                        comp = cond.comparators[0]
                        if isinstance(comp, ast.Constant) and isinstance(comp.value, str):
                            src = [x for x in src if x != comp.value]
                        elif (isinstance(comp, ast.Attribute) and comp.attr == "name"
                                and isinstance(comp.value, ast.Name)
                                and comp.value.id in consts):
                            src = [x for x in src if x not in consts[comp.value.id]]
                else:
                    nm = ast.unparse(inner).strip()
                    if nm in consts:
                        src = [str(x) for x in consts[nm]]
                    elif nm in defaults:
                        src = re.findall(r'"([^"]+)"', defaults[nm])
                result.extend(x for x in src if x not in result)
    return result


def build(root: Path, only: set[str] | None = None) -> dict[str, dict[str, Any]]:
    """正表を生成する。only (バックエンド ID の集合) を渡したときは該当ジェネレータだけ走る。

    浅い submodule checkout (--depth 1) では vllm / sglang のジェネレータが参照ファイルを
    見つけられず落ちるため、`--only basalt` や `--only freetoken-fork` が他のバックエンドの
    成否に巻き込まれないようにする (README の「1 バックエンドだけ再生成」の実現)。
    """
    want = only or set()

    def need(name: str) -> bool:
        return not want or name in want

    tables: dict[str, dict[str, Any]] = {}
    if need("freetoken"):
        tables["freetoken"] = gen_freetoken(root)
    if need("sglang"):
        tables["sglang"] = gen_sglang(root)
    if need("vllm"):
        tables["vllm"] = gen_vllm(root)
    if need("llamacpp"):
        tables["llamacpp"] = gen_llamacpp(root)
    # Strata (module/strata): submodule 取得済みなら serve/server.py の argparse から生成
    if need("strata"):
        from . import strata_setup
        if (strata_setup.setup_dir(_repo(root, "strata")) / "serve" / "server.py").exists():
            tables["strata"] = gen_strata(root)
        else:
            print("strata: module/strata が未クローンのため skip", flush=True)
    # Project Maya (module/maya): submodule 取得済みなら maya.py の argparse から生成
    if need("maya"):
        if (_repo(root, "maya") / "maya.py").exists():
            tables["maya"] = gen_maya(root)
        else:
            print("maya: module/maya が未クローンのため skip", flush=True)
    # Basalt (module/basalt): submodule 取得済みなら data/flags.toml [server] (0.7 以前は serve/config.py) から生成
    if need("basalt"):
        if (_repo(root, "basalt") / "serve" / "config.py").exists():
            tables["basalt"] = gen_basalt(root)
        else:
            print("basalt: module/basalt が未クローンのため skip", flush=True)
    # llm-server (module/llm-server): submodule 取得済みなら crates/server/src/main.rs から生成
    if need("llm-server"):
        if (_repo(root, "llm-server") / "crates" / "server" / "src" / "main.rs").exists():
            tables["llm-server"] = gen_llm_server(root)
        else:
            print("llm-server: module/llm-server が未クローンのため skip", flush=True)
    # フォーク (module/fork/<name>): clone 済みなら fork ソースから正表を生成。
    # ディレクトリ名は大小文字を無視して解決 (git clone 既定のリポジトリ名 Strata / FreeToken にも対応)。
    # 未 clone 時は skip し、backends.py の TABLE_FALLBACK で基底表が流用される。
    ft = _fork_dir(root, "freetoken") if need("freetoken-fork") else None
    if ft and (ft / "python/freetoken/server/args.py").exists():
        tables["freetoken-fork"] = gen_freetoken(root, str(ft.relative_to(root / "module")))
    else:
        if need("freetoken-fork"):
            print("freetoken-fork: module/fork/freetoken が未クローンのため skip", flush=True)
    # Strata (fork) (module/fork/strata): フォーク clone の serve/server.py から正表を生成。
    # (deepseek/ ツールキットと同じ clone。DeepSeek 専用バックエンドは廃止 = フォークへ合流予定のため)
    sf = _fork_dir(root, "strata") if need("strata-fork") else None
    if sf:
        from . import strata_setup
        sf = strata_setup.setup_dir(sf)
    if sf and (sf / "serve" / "server.py").exists():
        tables["strata-fork"] = gen_strata(root, str(sf.relative_to(root / "module")))
    else:
        if need("strata-fork"):
            print("strata-fork: module/fork/strata が未クローンのため skip", flush=True)
    return tables


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT), help="llm-launcher プロジェクトルート")
    ap.add_argument("--out", default="src/llm_launcher/fields")
    ap.add_argument("--only", default="", help="生成するバックエンド (カンマ区切り)。空=全て")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    want = {x.strip() for x in a.only.split(",") if x.strip()}
    tables = build(root, want or None)
    if want:
        unknown = want - set(tables)
        if unknown:
            raise SystemExit(f"未知のバックエンド、または未クローンで skip: {', '.join(sorted(unknown))} "
                             f"(今回生成: {', '.join(sorted(tables)) or 'なし'})")
        tables = {k: v for k, v in tables.items() if k in want}
    outdir = root / a.out
    outdir.mkdir(parents=True, exist_ok=True)
    for name, tbl in tables.items():
        # 正表は CLI 引数の生成物。"--" で始まらない行は backends.py 側で literal 定義した
        # GUI 項目 (kernel_optimization 等) の記録なので、再生成でも失わないよう引き継ぐ。
        prev = outdir / f"{name}.json"
        if prev.exists():
            for key, spec in json.loads(prev.read_text("utf-8")).items():
                if not key.startswith("--"):
                    tbl.setdefault(key, spec)
        prev.write_text(
            json.dumps(tbl, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        print(f"{name}: {len(tbl)} flags -> {prev}")


if __name__ == "__main__":
    main()
