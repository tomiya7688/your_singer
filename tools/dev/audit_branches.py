#!/usr/bin/env python3
"""リモートブランチの取り込み状況を棚卸し・整理する補助スクリプト。"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PROTECTED_PREFIXES = ("origin/backup/",)
ISSUE_PATTERN = re.compile(r"issue-(\d+)")
CHERRY_LIMIT = 20


def run_git(args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    """
    {
      責務: [run_git: gitコマンドを実行してUTF-8テキスト結果を取得する]
      引数: [args: gitサブコマンド引数, check: 非ゼロ終了時に例外を送出するか]
      戻り値: [completed: 実行結果]
    }
    """
    return subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def list_remote_branches(base_ref: str) -> list[dict[str, str]]:
    """
    {
      責務: [list_remote_branches: origin配下のリモートブランチ一覧とメタ情報を取得する]
      引数: [base_ref: 比較基準ブランチ]
      戻り値: [branches: ブランチ名・更新日・最新メッセージの辞書一覧]
    }
    """
    fmt = "%(refname:short)\t%(committerdate:short)\t%(subject)"
    result = run_git(
        ["for-each-ref", "--sort=-committerdate", f"--format={fmt}", "refs/remotes/origin"]
    )
    branches: list[dict[str, str]] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t", 2)
        name = parts[0]
        if name in ("origin", "origin/HEAD", base_ref):
            continue
        branches.append(
            {
                "name": name,
                "date": parts[1] if len(parts) > 1 else "",
                "subject": parts[2] if len(parts) > 2 else "",
            }
        )
    return branches


def list_merged_ancestors(base_ref: str) -> set[str]:
    """
    {
      責務: [list_merged_ancestors: base_refに祖先として取り込み済みのリモートブランチ集合を取得する]
      引数: [base_ref: 比較基準ブランチ]
      戻り値: [merged: 取り込み済みブランチ名の集合]
    }
    """
    result = run_git(["branch", "-r", "--merged", base_ref], check=False)
    merged: set[str] = set()
    for line in result.stdout.splitlines():
        name = line.strip().lstrip("* ").strip()
        if name and "->" not in name:
            merged.add(name)
    return merged


def classify_branch(
    branch_name: str, base_ref: str, merged_ancestors: set[str]
) -> dict[str, object]:
    """
    {
      責務: [classify_branch: 1つのリモートブランチを基準ブランチと比較し分類する]
      引数: [branch_name: 対象ブランチ名, base_ref: 比較基準ブランチ, merged_ancestors: 取り込み済み集合]
      戻り値: [info: 分類・差分コミット数・変更ファイル一覧を含む辞書]
    }
    """
    is_protected = any(branch_name.startswith(prefix) for prefix in PROTECTED_PREFIXES)
    if branch_name in merged_ancestors:
        return {"status": "merged_ancestor", "protected": is_protected, "ahead": 0, "files": []}

    count_res = run_git(["rev-list", "--count", f"{base_ref}..{branch_name}"], check=False)
    ahead = (
        int(count_res.stdout.strip())
        if count_res.returncode == 0 and count_res.stdout.strip().isdigit()
        else 0
    )

    diff_res = run_git(["diff", "--name-only", f"{base_ref}...{branch_name}"], check=False)
    changed_files = [f for f in diff_res.stdout.splitlines() if f.strip()]
    if diff_res.returncode == 0 and not changed_files:
        return {"status": "empty_diff", "protected": is_protected, "ahead": ahead, "files": []}

    if 0 < ahead <= CHERRY_LIMIT:
        cherry = run_git(["cherry", base_ref, branch_name], check=False)
        unpicked = [ln for ln in cherry.stdout.splitlines() if ln.startswith("+ ")]
        if cherry.returncode == 0 and not unpicked:
            return {"status": "merged_cherry", "protected": is_protected, "ahead": 0, "files": []}
        ahead = len(unpicked)

    return {
        "status": "unmerged",
        "protected": is_protected,
        "ahead": ahead,
        "files": changed_files,
    }


def extract_issue_number(branch_name: str) -> int | None:
    """
    {
      責務: [extract_issue_number: ブランチ名からIssue番号を抽出する]
      引数: [branch_name: 対象ブランチ名]
      戻り値: [issue_number: 抽出した番号またはNone]
    }
    """
    match = ISSUE_PATTERN.search(branch_name)
    return int(match.group(1)) if match else None


def build_audit_report(base_ref: str) -> dict[str, object]:
    """
    {
      責務: [build_audit_report: 全リモートブランチを分類して集計レポートを作成する]
      引数: [base_ref: 比較基準ブランチ]
      戻り値: [report: 集計件数と各ブランチ詳細]
    }
    """
    branches = list_remote_branches(args_base := base_ref)
    merged_ancestors = list_merged_ancestors(args_base)
    records: list[dict[str, object]] = []
    counts = {"merged_ancestor": 0, "merged_cherry": 0, "empty_diff": 0, "unmerged": 0}

    with ThreadPoolExecutor(max_workers=8) as executor:
        infos = list(
            executor.map(
                lambda b: classify_branch(b["name"], args_base, merged_ancestors), branches
            )
        )

    for branch, info in zip(branches, infos):
        status = str(info["status"])
        counts[status] += 1
        records.append(
            {
                **branch,
                **info,
                "issue": extract_issue_number(branch["name"]),
            }
        )
    return {"base_ref": base_ref, "total": len(records), "counts": counts, "branches": records}


def delete_merged_branches(records: list[dict[str, object]], execute: bool) -> list[str]:
    """
    {
      責務: [delete_merged_branches: 取り込み済み・差分なしブランチを削除または対象一覧を返す]
      引数: [records: 棚卸し結果一覧, execute: Trueなら実際にリモート削除する]
      戻り値: [targets: 削除対象ブランチ名の一覧]
    }
    """
    deletable_statuses = {"merged_ancestor", "merged_cherry", "empty_diff"}
    targets = [
        str(rec["name"])
        for rec in records
        if rec["status"] in deletable_statuses and not rec["protected"]
    ]
    if not execute or not targets:
        return targets

    # origin/プレフィックスを外してバッチ単位で削除する
    short_names = [name.removeprefix("origin/") for name in targets]
    batch_size = 20
    for index in range(0, len(short_names), batch_size):
        chunk = short_names[index : index + batch_size]
        run_git(["push", "origin", "--delete", *chunk], check=False)
    return targets


def parse_args() -> argparse.Namespace:
    """
    {
      責務: [parse_args: CLI引数を解析する]
      戻り値: [args: 解析済み引数]
    }
    """
    parser = argparse.ArgumentParser(description="リモートブランチの棚卸しと不要ブランチ整理")
    parser.add_argument(
        "--base", default="origin/main", help="比較基準ブランチ (既定: origin/main)"
    )
    parser.add_argument("--json", type=Path, help="詳細結果をJSON出力するパス")
    parser.add_argument(
        "--delete-merged", action="store_true", help="取り込み済みブランチを削除対象にする"
    )
    parser.add_argument("--execute", action="store_true", help="実際にリモート削除を実行する")
    return parser.parse_args()


def main() -> int:
    """
    {
      責務: [main: 棚卸しを実行し要約表示とオプション処理を行う]
      戻り値: [exit_code: 終了コード]
    }
    """
    args = parse_args()
    report = build_audit_report(args.base)
    counts = report["counts"]
    print(f"対象ブランチ総数: {report['total']} (基準: {args.base})")
    print(f"  merged_ancestor: {counts['merged_ancestor']}")
    print(f"  merged_cherry:   {counts['merged_cherry']}")
    print(f"  empty_diff:      {counts['empty_diff']}")
    print(f"  unmerged:        {counts['unmerged']}")

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON保存: {args.json}")

    if args.delete_merged:
        targets = delete_merged_branches(report["branches"], execute=args.execute)
        mode = "削除実行" if args.execute else "削除予定(dry-run)"
        print(f"{mode}: {len(targets)}件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
