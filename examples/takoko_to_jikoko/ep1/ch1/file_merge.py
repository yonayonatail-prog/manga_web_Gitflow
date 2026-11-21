import re
from pathlib import Path

# 出力ファイル名
OUTPUT_FILE_NAME = "combined.txt"


def natural_sort_key(path: Path):
    """ファイル名に含まれる数値を考慮して自然順（1, 2, 10の順）でソートするためのキー関数"""
    return [
        int(text) if text.isdigit() else text.lower()
        for text in re.split(r"(\d+)", path.name)
    ]


def merge_text_files():
    # スクリプトが置かれているフォルダを取得
    folder = Path(__file__).resolve().parent

    # フォルダ内の .txt ファイルを取得（出力ファイル自身は除外）
    txt_files = [
        f
        for f in folder.glob("*.txt")
        if f.is_file() and f.name != OUTPUT_FILE_NAME
    ]

    if not txt_files:
        print("結合対象の .txt ファイルが見つかりませんでした。")
        return

    # 連番順にソート
    txt_files.sort(key=natural_sort_key)

    output_path = folder / OUTPUT_FILE_NAME

    print(f"結合対象ファイル ({len(txt_files)}件):")
    for f in txt_files:
        print(f" - {f.name}")

    # ファイルを結合して書き込み
    with open(output_path, "w", encoding="utf-8") as outfile:
        for f in txt_files:
            content = f.read_text(encoding="utf-8")
            outfile.write(content)

            # ファイル末尾に改行がない場合は改行を補う
            if content and not content.endswith("\n"):
                outfile.write("\n")

    print(f"\n完了: '{output_path.name}' に結合しました。")


if __name__ == "__main__":
    merge_text_files()