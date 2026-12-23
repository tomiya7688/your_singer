"""PreToolUse フック: 実装はサブエージェントに任せる方針を強制する。
  1) 主担当(agent_id なし)がソースコードを Edit / Write / NotebookEdit するのを拒否する
  2) Agent / Task の呼び出しで、使うモデルが決まらないものを拒否する
  3) バックグラウンドの実装担当の起動を、バッチ計画(artifacts/batch-plan.json)の件数で止める
拒否は permissionDecision "deny" の JSON を返す。通す時と例外・不正な入力は、何も出力せず終了コード0。
"""

import datetime
import json
import os
import re
import sys
import tempfile

EDIT_TOOLS = ("Edit", "Write", "NotebookEdit")
AGENT_TOOLS = ("Agent", "Task")
SOURCE_EXTENSIONS = tuple(
    ".py .gd .js .jsx .ts .tsx .mjs .cjs .cs .cpp .cc .c .h .hpp .rs .go .java .kt .swift .rb .php "
    ".lua .sh .ps1 .psm1 .bat .cmd .html .css .scss .vue .svelte .sql .shader .glsl .gdshader .ipynb".split()
)
# model の指定が必須になる汎用の型(None は subagent_type の省略)
GENERIC_TYPES = (None, "", "general-purpose", "claude")
# 端末固有の作業用フォルダは配布版では持たない
SCRATCH_DIR = None

EDIT_REASON = (
    "[delegate_impl] 主担当はソースコードを直接編集できません。"
    'Agent ツールで subagent_type="implementer"(haiku、基本)、難しい実装は "implementer-sonnet"、'
    '設計をまたぐ難所は "implementer-opus" に、対象ファイル・変更内容・検証コマンドを渡して書かせてください。'
    "Bash などで回り込んで書かないでください。"
    '呼び出し例: Agent(subagent_type="implementer", model="haiku", description="…", prompt="対象ファイル: … / 変更内容: … / 検証コマンド: …")'
)
# 実装担当の型と、その型で許可する model の対応
IMPLEMENTER_MODELS = {
    "implementer": "haiku",
    "implementer-sonnet": "sonnet",
    "implementer-opus": "opus",
}
AGENT_REASON = (
    "[delegate_impl] サブエージェントのモデルが指定されていません。model を指定して呼び直してください。"
    '基本は "haiku"、高度な作業は "sonnet" か "opus" です。'
    '呼び出し例: Agent(subagent_type="general-purpose", model="haiku", …)'
)
# 台帳の既定の保存先(artifacts/ は Git 無視対象)。環境変数 YOURSINGER_AGENT_LEDGER で上書きできる
LEDGER_DEFAULT = "/home/user/your_singer/artifacts/agent-ledger.jsonl"
# implementer-sonnet の利用割合の上限(%)。台帳の実装担当3種の合計に対する比率で判定する
SONNET_MAX_PERCENT = 5
# implementer-opus を通すための環境変数。"1" のときだけ許可する(既定は拒否)
OPUS_ALLOW_ENV = "CLAUDE_ALLOW_OPUS"
# バッチ計画ファイルの名前と、保存先を差し替える環境変数
BATCH_PLAN_NAME = "batch-plan.json"
BATCH_PLAN_ENV = "YOURSINGER_BATCH_PLAN"
# 独立単位がこの件数未満のバッチは、under_eight_reason に理由が必要
BATCH_MIN_UNITS = 8
BATCH_MISSING_REASON = (
    "[delegate_impl] バッチ計画ファイルがありません。バックグラウンドで実装担当を起動する前に、"
    "python3 tools/dev/batch_plan.py init で独立単位を登録してください。"
)
BATCH_BROKEN_REASON = (
    "[delegate_impl] バッチ計画ファイルを読めないか、形式が正しくありません"
    "（batch_id と units が必要です）。tools/dev/batch_plan.py reset で作り直してください。"
)
BATCH_LEDGER_REASON = "[delegate_impl] 台帳を読めないため、バッチの起動数を確かめられません。台帳を直してから起動してください。"


# {
#   "責務": {"normalize": "パスを比較できる形にそろえる"},
#   "処理": ["相対パスを基準フォルダに結合する", "区切り文字と .. を整理する", "実体パスに直し、大文字小文字をそろえる"],
#   "引数": {"path": "対象のパス", "cwd": "相対パスの基準フォルダ"},
#   "戻り値": {"normalized": "正規化した絶対パス"}
# }
def normalize(path, cwd=""):
    joined = path if os.path.isabs(path) else os.path.join(cwd, path)
    return os.path.normcase(os.path.realpath(os.path.normpath(joined)))


# {
#   "責務": {"relative_inside": "パスがフォルダの下にある場合に、そこからの相対部分を返す"},
#   "処理": ["基準フォルダを正規化する", "前方一致を区切り文字込みで判定する"],
#   "引数": {"target": "正規化済みの対象パス", "base": "基準フォルダ"},
#   "戻り値": {"relative": "フォルダの下なら相対パス、違えば None"}
# }
def relative_inside(target, base):
    prefix = normalize(base).rstrip(os.sep) + os.sep
    return target[len(prefix) :] if target.startswith(prefix) else None


# {
#   "責務": {"home_dir": "利用者のホームフォルダを返す"},
#   "処理": ["USERPROFILE を優先し、無ければ ~ を展開する"],
#   "引数": {},
#   "戻り値": {"home": "ホームフォルダのパス"}
# }
def home_dir():
    return os.environ.get("USERPROFILE") or os.path.expanduser("~")


# {
#   "責務": {"is_exempt": "主担当でも編集してよい場所かを判定する"},
#   "処理": ["プロジェクト外の一時フォルダの下なら許可する", "ホームの .claude の下なら許可する", ".claude/worktrees の下は許可しない"],
#   "引数": {"target": "正規化済みの対象パス"},
#   "戻り値": {"exempt": "許可する場所なら True"}
# }
def is_exempt(target):
    scratch = [SCRATCH_DIR, os.environ.get("TEMP"), os.environ.get("TMP")]
    # Linux は TEMP/TMP が無いことが多いため、TMPDIR と標準の一時フォルダも除外する
    scratch += [os.environ.get("TMPDIR"), tempfile.gettempdir()]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        scratch.append(os.path.join(local, "Temp"))
    # プロジェクト自体が一時フォルダの下にある場合は、その中を一時ファイル扱いにしない
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    in_project = bool(project) and relative_inside(target, project) is not None
    if not in_project and any(
        base and relative_inside(target, base) is not None for base in scratch
    ):
        return True

    relative = relative_inside(target, os.path.join(home_dir(), ".claude"))
    if relative is None:
        return False
    # worktree の中身はプロジェクトのソースなので、設定フォルダ扱いにしない
    parts = relative.split(os.sep)
    in_worktree = parts[0] == "worktrees" or any(
        pair == (".claude", "worktrees") for pair in zip(parts, parts[1:])
    )
    return not in_worktree


# {
#   "責務": {"check_edit": "規則1(主担当のソースコード編集)を判定する"},
#   "処理": ["サブエージェントの呼び出しは通す", "対象パスの拡張子を確かめる", "除外する場所でなければ拒否する"],
#   "引数": {"data": "フックの入力全体", "tool_input": "ツールの入力"},
#   "戻り値": {"reason": "拒否する場合は理由、通す場合は None"}
# }
def check_edit(data, tool_input):
    if data.get("agent_id"):
        return None
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not path:
        return None
    target = normalize(path, data.get("cwd") or "")
    # Windows は末尾の空白とピリオドを無視して保存するため、取り除いて判定する
    if not target.rstrip(" .").lower().endswith(SOURCE_EXTENSIONS):
        return None
    return None if is_exempt(target) else EDIT_REASON


# {
#   "責務": {"read_frontmatter": "エージェント定義の frontmatter を読む"},
#   "処理": ["先頭の --- から次の --- までを取り出す", "字下げのない key: value を辞書にする"],
#   "引数": {"path": "定義ファイルのパス"},
#   "戻り値": {"fields": "frontmatter の項目。無ければ空の辞書"}
# }
def read_frontmatter(path):
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        lines = handle.read().splitlines()
    fields = {}
    if not lines or lines[0].strip() != "---":
        return fields
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = re.match(r"([A-Za-z][\w-]*)\s*:(.*)$", line)
        if match:
            fields[match.group(1)] = match.group(2).strip().strip("\"'").strip()
    return fields


# {
#   "責務": {"find_definition": "指定した型のエージェント定義を探す"},
#   "処理": ["CLAUDE_PROJECT_DIR(無ければ cwd)、利用者の順に agents フォルダを調べる", "frontmatter の name の一致を優先し、次にファイル名の一致を使う"],
#   "引数": {"name": "subagent_type の値", "cwd": "CLAUDE_PROJECT_DIR が無い場合の基準フォルダ"},
#   "戻り値": {"fields": "見つかった定義の frontmatter。無ければ None"}
# }
def find_definition(name, cwd):
    # cwd はサブフォルダに移ることがあるため、プロジェクトの根を指す環境変数を優先する
    project = os.environ.get("CLAUDE_PROJECT_DIR") or cwd
    roots = ([project] if project else []) + [home_dir()]
    for root in roots:
        folder = os.path.join(root, ".claude", "agents")
        if not os.path.isdir(folder):
            continue
        by_file = None
        for entry in sorted(os.listdir(folder)):
            if not entry.lower().endswith(".md"):
                continue
            fields = read_frontmatter(os.path.join(folder, entry))
            if fields.get("name") == name:
                return fields
            if entry[:-3].lower() == name.lower():
                by_file = fields
        if by_file is not None:
            return by_file
    return None


# {
#   "責務": {"count_implementer_allows": "台帳から実装担当の許可件数を型ごとに数える"},
#   "処理": ["台帳が無ければ全件 0 とする", "1行ずつ JSON として読み、壊れた行と辞書でない行は飛ばす", "kind=agent かつ decision=allow で subagent_type が実装担当3種の行を数える"],
#   "引数": {"path": "台帳のパス"},
#   "戻り値": {"counts": "型名から件数への辞書。台帳が読めない時は None"},
#   "エラー": "例外を外へ出さない。読めない時は None を返し、呼び出し側は通す"
# }
def count_implementer_allows(path):
    counts = {name: 0 for name in IMPLEMENTER_MODELS}
    if not os.path.exists(path):
        return counts
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if row.get("kind") == "agent" and row.get("decision") == "allow":
                    name = row.get("subagent_type")
                    if name in counts:
                        counts[name] += 1
    except Exception:
        # 台帳が読めない時はフックで作業を止めない
        return None
    return counts


# {
#   "責務": {"usage_limit_reason": "実装担当の利用割合の上限を判定し、超える時は拒否理由を返す"},
#   "処理": ["implementer-opus は CLAUDE_ALLOW_OPUS=1 のときだけ通し、それ以外は拒否する", "implementer-sonnet は台帳の件数に今回の1件を足して割合を求め、上限を超えたら拒否する", "上限のない型(haiku など)は通す", "台帳が読めない時は通す"],
#   "引数": {"name": "subagent_type の値", "ledger": "台帳のパス"},
#   "戻り値": {"reason": "拒否する場合は理由、通す場合は None"}
# }
def usage_limit_reason(name, ledger):
    if name == "implementer-opus":
        if os.environ.get(OPUS_ALLOW_ENV) == "1":
            return None
        return (
            "[delegate_impl] implementer-opus は利用者が指示した場合だけ使えます（目安は0%）。"
            "implementer（haiku）で行うか、利用者の指示を得てください。"
        )
    if name != "implementer-sonnet":
        return None
    counts = count_implementer_allows(ledger)
    if counts is None:
        return None
    sonnet = counts[name]
    total = sum(counts.values())
    # (sonnet+1)/(total+1) > 上限% を、割り算を避けて整数の比較で確かめる
    if (sonnet + 1) * 100 <= (total + 1) * SONNET_MAX_PERCENT:
        return None
    percent = (sonnet + 1) * 100 / (total + 1)
    return (
        f"[delegate_impl] implementer-sonnet は全体の{SONNET_MAX_PERCENT}%以下が目安です。"
        f"今回を含めると{percent:.1f}%（{sonnet + 1}件/{total + 1}件）になるため拒否します。"
        "implementer（haiku）で行うか、利用者の指示を得てください。"
    )


# {
#   "責務": {"is_background": "サブエージェントをバックグラウンドで起動するかを判定する"},
#   "処理": ["run_in_background が true、または文字列の true のときだけ真とする"],
#   "引数": {"tool_input": "ツールの入力"},
#   "戻り値": {"background": "バックグラウンド起動なら True"}
# }
def is_background(tool_input):
    value = tool_input.get("run_in_background")
    return value is True or str(value).strip().lower() == "true"


# {
#   "責務": {"batch_plan_path": "バッチ計画ファイルの保存先を決める"},
#   "処理": ["環境変数 YOURSINGER_BATCH_PLAN があればそのパスを使う", "無ければ台帳と同じフォルダの batch-plan.json を使う"],
#   "引数": {},
#   "戻り値": {"path": "バッチ計画ファイルのパス"}
# }
def batch_plan_path():
    return os.environ.get(BATCH_PLAN_ENV) or os.path.join(
        os.path.dirname(os.path.abspath(ledger_path())), BATCH_PLAN_NAME
    )


# {
#   "責務": {"load_batch_plan": "バッチ計画ファイルを読み、形式を確かめる"},
#   "処理": ["ファイルが無ければ None を返す", "JSON の辞書で、batch_id(空でない値)と units(リスト)があるか確かめる", "形式が違えば ValueError を出す"],
#   "引数": {"path": "バッチ計画ファイルのパス"},
#   "戻り値": {"plan": "計画の辞書。ファイルが無ければ None"},
#   "エラー": "読めない・形式が違う時は OSError か ValueError を出す（呼び出し側で拒否する）"
# }
def load_batch_plan(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8-sig") as handle:
        plan = json.load(handle)
    if (
        not isinstance(plan, dict)
        or not str(plan.get("batch_id") or "").strip()
        or not isinstance(plan.get("units"), list)
    ):
        raise ValueError("バッチ計画の形式が正しくありません")
    return plan


# {
#   "責務": {"count_batch_started": "台帳のうち、指定したバッチで起動を許可された件数を数える"},
#   "処理": ["台帳が無ければ 0 とする", "1行ずつ JSON として読み、壊れた行と辞書でない行は飛ばす", "kind=agent かつ decision=allow かつ batch_id が一致する行を数える"],
#   "引数": {"path": "台帳のパス", "batch_id": "バッチの識別子"},
#   "戻り値": {"count": "起動済みの件数。台帳が読めない時は None"},
#   "エラー": "例外を外へ出さない。読めない時は None を返し、呼び出し側は拒否する"
# }
def count_batch_started(path, batch_id):
    if not os.path.exists(path):
        return 0
    count = 0
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict):
                    continue
                if (
                    row.get("kind") == "agent"
                    and row.get("decision") == "allow"
                    and row.get("batch_id") == batch_id
                ):
                    count += 1
    except Exception:
        return None
    return count


# {
#   "責務": {"batch_gate_reason": "バックグラウンドの実装担当の起動を、バッチ計画の件数で制限する"},
#   "処理": ["計画ファイルを読む（無い・壊れている時は拒否）", "units が8件未満で under_eight_reason が空なら拒否する", "台帳で同じ batch_id の起動済み件数を数え、units の件数に達していたら拒否する"],
#   "引数": {"plan_path": "バッチ計画ファイルのパス", "ledger": "台帳のパス"},
#   "戻り値": {"reason": "拒否する場合は理由、通す場合は None"}
# }
def batch_gate_reason(plan_path, ledger):
    try:
        plan = load_batch_plan(plan_path)
    except (OSError, ValueError):
        return BATCH_BROKEN_REASON
    if plan is None:
        return BATCH_MISSING_REASON
    units = plan["units"]
    if len(units) < BATCH_MIN_UNITS and not str(plan.get("under_eight_reason") or "").strip():
        return (
            f"[delegate_impl] バッチの独立単位が{BATCH_MIN_UNITS}件未満（{len(units)}件）です。"
            "under_eight_reason に理由を書くか、単位を増やしてください。"
        )
    started = count_batch_started(ledger, plan["batch_id"])
    if started is None:
        return BATCH_LEDGER_REASON
    if started >= len(units):
        return (
            f"[delegate_impl] バッチ計画の units は{len(units)}件で、起動済みが{started}件のため、"
            "これ以上バックグラウンドで起動できません。計画に単位を追加するか、次のバッチへ進んでください。"
        )
    return None


# {
#   "責務": {"check_agent": "規則2(サブエージェントのモデル指定と利用割合の上限)を判定する"},
#   "処理": ["実装担当の型は、model が対応しない場合に拒否する", "実装担当の型は、利用割合の上限を超える場合に拒否する(model 省略でも判定する)", "model 指定、fork、プラグインの型は通す", "汎用の型は拒否する", "定義ファイルがあって model が無ければ拒否する"],
#   "引数": {"data": "フックの入力全体", "tool_input": "ツールの入力"},
#   "戻り値": {"reason": "拒否する場合は理由、通す場合は None"}
# }
def check_agent(data, tool_input):
    name = tool_input.get("subagent_type")
    model = tool_input.get("model")
    # 実装担当の型は、対応する model のときだけ通す(model 未指定は従来どおり定義ファイルで判定する)
    if name in IMPLEMENTER_MODELS:
        expected = IMPLEMENTER_MODELS[name]
        if model and str(model).strip().lower() != expected:
            return (
                f'[delegate_impl] "{name}" の model は "{expected}" のみ許可されています。'
                f'model="{expected}" を指定して呼び直してください。'
            )
        # model を省略しても割合の上限を迂回できないよう、model の有無に関係なく判定する
        limit = usage_limit_reason(name, ledger_path())
        if limit:
            return limit
        # バックグラウンドの実装担当は、バッチ計画の件数を超えて起動させない
        if is_background(tool_input):
            gate = batch_gate_reason(batch_plan_path(), ledger_path())
            if gate:
                return gate
        if model:
            return None
    if model:
        return None
    if name in GENERIC_TYPES:
        return AGENT_REASON
    if name == "fork" or ":" in name:
        return None
    fields = find_definition(name, data.get("cwd") or "")
    # 定義ファイルが無い型は組み込みとみなして通す
    if fields is None or fields.get("model"):
        return None
    return AGENT_REASON


# {
#   "責務": {"ledger_path": "台帳ファイルの保存先を決める"},
#   "処理": ["環境変数 YOURSINGER_AGENT_LEDGER があればそのパスを使う", "無ければ既定の artifacts の台帳を使う"],
#   "引数": {},
#   "戻り値": {"path": "台帳ファイルのパス"}
# }
def ledger_path():
    return os.environ.get("YOURSINGER_AGENT_LEDGER") or LEDGER_DEFAULT


# {
#   "責務": {"gated_batch_id": "バッチ計画の対象になる起動なら、そのバッチの識別子を返す"},
#   "処理": ["実装担当の型でバックグラウンド起動のときだけ対象にする", "計画ファイルを読み、batch_id を返す", "計画が無い・読めない時は None を返す"],
#   "引数": {"tool_input": "ツールの入力"},
#   "戻り値": {"batch_id": "対象の起動ならバッチの識別子、対象外なら None"},
#   "エラー": "例外を外へ出さない。読めない時は None を返す"
# }
def gated_batch_id(tool_input):
    if tool_input.get("subagent_type") not in IMPLEMENTER_MODELS or not is_background(tool_input):
        return None
    try:
        plan = load_batch_plan(batch_plan_path())
    except (OSError, ValueError):
        return None
    return plan["batch_id"] if plan else None


# {
#   "責務": {"record_ledger": "判定を台帳に1行追記する"},
#   "処理": ["現在時刻(ISO8601)と判定内容を1つの JSON 行にする", "親フォルダが無ければ作る", "行を追記する", "書き込みの失敗は握りつぶす"],
#   "引数": {"kind": "agent か edit", "decision": "allow か deny", "tool": "ツール名", "tool_input": "ツールの入力", "target_path": "編集対象のパス。agent の場合は None", "batch_id": "バッチ計画の対象なら識別子、それ以外は None"},
#   "戻り値": {},
#   "副作用": {"file": "台帳ファイルに JSON 1行を追記する"},
#   "エラー": "例外を外へ出さない。判定結果は変えない"
# }
def record_ledger(kind, decision, tool, tool_input, target_path=None, batch_id=None):
    try:
        path = ledger_path()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        is_agent = kind == "agent"
        row = {
            "ts": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "kind": kind,
            "decision": decision,
            "subagent_type": tool_input.get("subagent_type") if is_agent else None,
            "model": tool_input.get("model") if is_agent else None,
            "tool": tool,
            "file": None if is_agent else target_path,
            "batch_id": batch_id if is_agent else None,
        }
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        # 台帳はあくまで集計用。失敗してもフックの判定を変えない
        pass


# {
#   "責務": {"main": "フックの入力を読み、拒否する場合だけ JSON を出力する"},
#   "処理": ["利用者の逃げ道の環境変数を確認する", "利用者側に同じフックがあれば任せる", "stdin を UTF-8 の JSON として読む", "ツールに応じた規則で判定する", "拒否の理由があれば出力する"],
#   "引数": {},
#   "戻り値": [],
#   "副作用": {"stdout": "拒否する場合に permissionDecision の JSON を書く"}
# }
def main():
    if os.environ.get("CLAUDE_ALLOW_DIRECT_IMPL") == "1":
        return
    # 利用者の端末に同じフックがある場合はそちらに任せる（端末固有の除外を保ち、二重に拒否しない）
    user_hook = os.path.join(home_dir(), ".claude", "hooks", "delegate_impl.py")
    if os.path.isfile(user_hook) and not os.path.samefile(user_hook, __file__):
        return
    data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig", "replace"))
    tool = data.get("tool_name")
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return

    reason = None
    if tool in EDIT_TOOLS:
        reason = check_edit(data, tool_input)
        # 許可された編集は件数が多すぎるため、拒否したものだけ記録する
        if reason:
            record_ledger(
                "edit",
                "deny",
                tool,
                tool_input,
                tool_input.get("file_path") or tool_input.get("notebook_path"),
            )
    elif tool in AGENT_TOOLS:
        reason = check_agent(data, tool_input)
        record_ledger(
            "agent",
            "deny" if reason else "allow",
            tool,
            tool_input,
            batch_id=gated_batch_id(tool_input),
        )

    if reason:
        output = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
        sys.stdout.write(json.dumps(output, ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # フック自体の不具合で作業を止めない
        pass
