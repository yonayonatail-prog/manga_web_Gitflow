import os
import json
import shutil
from PIL import Image

TARGET_DIR = r"benchmarks/seg_comparison/inputs"
os.makedirs(TARGET_DIR, exist_ok=True)

test_cases = [
    {
        "id": "panel_01_single_mio",
        "category": "single_person",
        "source": "examples/psd/ep1/ep01_p001_01.jpg",
        "title": "単独・澪（全身立ち絵・夜道）",
        "character": "mio",
        "challenge": "標準的な全身コマ。足元と暗いアスファルトの分離、衣服の輪郭精度。"
    },
    {
        "id": "panel_02_closeup_emi",
        "category": "closeup_face",
        "source": "examples/psd/ep1/ep01_p004_04.jpg",
        "title": "単独・エミ（顔アップ・涙と髪）",
        "character": "emi",
        "challenge": "大粒の涙、頬のハイライト、前髪と輪郭の繊細なディテール保持。"
    },
    {
        "id": "panel_03_fine_hair_emi",
        "category": "fine_hair",
        "source": "examples/psd/ep1/ep01_p003_04.jpg",
        "title": "細い髪・エミ（縦長初登場・街灯逆光）",
        "character": "emi",
        "challenge": "逆光で散る繊細な髪先の毛束。背景の夜空・街灯光との境界。"
    },
    {
        "id": "panel_04_action_hair_emi",
        "category": "fine_hair_action",
        "source": "examples/psd/ep1/ep01_p006_05.jpg",
        "title": "細い髪・激しい追走アクション",
        "character": "emi",
        "challenge": "躍動する広がり髪、スピード線との交差、毛先フリンジの有無。"
    },
    {
        "id": "panel_05_multi_students",
        "category": "multi_person",
        "source": "examples/psd/ep1/ep01_p002_02.jpg",
        "title": "複数人物・新入生歓迎会（学生Aと友人）",
        "character": "student_a_and_friend",
        "challenge": "隣り合って座る2人の人物。個別人物の分離ができるか、一括抽出になるか。"
    },
    {
        "id": "panel_06_multi_emi_nagi",
        "category": "multi_person",
        "source": "examples/psd/ep1/ep01_p008_01.jpg",
        "title": "複数人物・対峙（エミと凪）",
        "character": "emi_and_nagi",
        "challenge": "対峙する2名の主要人物の切り分け、それぞれの個別マスク生成。"
    },
    {
        "id": "panel_07_overlap_scissors",
        "category": "overlap_prop",
        "source": "examples/psd/ep1/ep01_p008_03.jpg",
        "title": "重なり・壁ドンと巨大剪刀（小物の帰属）",
        "character": "emi_and_nagi_scissors",
        "challenge": "首筋に突き立てられた巨大なハサミ。武器・道具を人物のマスクに含めるか、背景扱いか。"
    },
    {
        "id": "panel_08_overlap_carry",
        "category": "overlap_characters",
        "source": "examples/psd/ep1/ep01_p012_05.jpg",
        "title": "重なり・気絶した澪を抱きかかえるエミ",
        "character": "emi_carrying_mio",
        "challenge": "密着・オクルージョンする2人物。澪だけ/エミだけの個別分離の成否。"
    },
    {
        "id": "panel_09_color_match_dark",
        "category": "color_match_dark",
        "source": "examples/psd/ep1/ep01_p007_01.jpg",
        "title": "背景色一致・暗い夜道と黒コート",
        "character": "emi",
        "challenge": "暗い路地の夜背景と黒いコートの同化。輪郭が背景に溶け込んで欠損しないか。"
    },
    {
        "id": "panel_10_color_match_white",
        "category": "color_match_white",
        "source": "examples/psd/ep1/ep01_p002_04.jpg",
        "title": "背景色一致・白い余白と肌・服",
        "character": "mio",
        "challenge": "白いコマ余白と肌・薄色服の同化。服のハイライトが抜けて穴があかないか。"
    }
]

prepared_manifest = []

for item in test_cases:
    src_path = item["source"]
    out_name = f"{item['id']}.png"
    out_path = os.path.join(TARGET_DIR, out_name)
    
    img = Image.open(src_path).convert("RGB")
    orig_w, orig_h = img.size
    
    # 1024px基準にリサイズ（長辺1024px、アスペクト比維持）
    max_dim = max(orig_w, orig_h)
    scale = 1024.0 / max_dim
    new_w = int(round(orig_w * scale))
    new_h = int(round(orig_h * scale))
    
    img_resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    img_resized.save(out_path, format="PNG")
    
    item_info = dict(item)
    item_info["input_path"] = out_path
    item_info["original_size"] = [orig_w, orig_h]
    item_info["benchmark_size"] = [new_w, new_h]
    item_info["scale"] = scale
    prepared_manifest.append(item_info)
    print(f"Prepared {item['id']}: {orig_w}x{orig_h} -> {new_w}x{new_h}")

manifest_path = os.path.join(TARGET_DIR, "manifest.json")
with open(manifest_path, "w", encoding="utf-8") as f:
    json.dump(prepared_manifest, f, ensure_ascii=False, indent=2)

print(f"\nManifest saved to {manifest_path}. Total: {len(prepared_manifest)} images.")
