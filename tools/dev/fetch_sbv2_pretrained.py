"""Style-Bert-VITS2の事前学習モデルを、ロックのhash検証付きでcacheへ取得する(開発・検証用)。

既存の StyleBertVits2BundleBuilder.download を使うため、不完全な取得や hash 不一致は公開されない。
"""

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools"))

import prepare_style_bert_vits2_bundle as bundle  # noqa: E402


# { 責務: [main: ロックの全リソースを並列に取得し、取得した件数を表示する] }
def main() -> None:
    cache = REPOSITORY / "artifacts" / "style-bert-vits2-downloads"
    output = REPOSITORY / "artifacts" / "style-bert-vits2-bundle-unused"
    builder = bundle.StyleBertVits2BundleBuilder(output, cache)
    downloads = [
        (
            f"https://huggingface.co/{resource['repo_id']}/resolve/{resource['revision']}/{entry['path']}",
            entry["sha256"],
        )
        for resource in builder.lock["resources"]
        for entry in resource["files"]
    ]
    with ThreadPoolExecutor(max_workers=3) as executor:
        paths = list(executor.map(lambda item: builder.download(*item), downloads))
    print(f"取得・検証済み: {len(paths)}件")


if __name__ == "__main__":
    main()
