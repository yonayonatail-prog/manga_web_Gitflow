import os
import json
from pathlib import Path
import numpy as np
from PIL import Image
import cv2

BASE_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = BASE_DIR / "outputs"
AUDIT_DIR = OUTPUT_DIR / "additional_audit"
MANIFEST_PATH = BASE_DIR / "inputs" / "manifest.json"

with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
    manifest = json.load(f)

# Detailed analysis per panel
defects_catalog = [
    {
        "id": "panel_01_single_mio",
        "title": "単独・澪（全身立ち絵・夜道）",
        "category": "single_person",
        "full_resolution": "3168x1344",
        "sam2_defects": {
            "fringe_px": "1-3 px (足元靴底、夜道アスファルトとの境界に黒トーン残留)",
            "hair_loss": "後頭部の短い毛先が丸まり、トーン背景を取り込み",
            "occlusion": "なし (単身)",
            "manual_edit_required": "足元の夜道黒トーン消去 (消しゴム修正 約2分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px (ほぼ完全吸着、境界フリンジ極小)",
            "hair_loss": "なし (毛先まで鋭利に保持)",
            "occlusion": "なし (単身)",
            "manual_edit_required": "ほぼ不要 (0分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "なし",
            "manual_edit_required": "靴底接地面の境界微小クリーンナップ (約30秒)"
        }
    },
    {
        "id": "panel_02_closeup_emi",
        "title": "単独・エミ（顔アップ・涙と髪）",
        "category": "closeup_face",
        "full_resolution": "2182x1952",
        "sam2_defects": {
            "fringe_px": "1-2 px (前髪の隙間の白余白が不完全、頬の涙のハイライトが抜ける)",
            "hair_loss": "前髪先端の鋭利さがやや鈍化",
            "occlusion": "なし",
            "manual_edit_required": "前髪隙間の背景抜き、涙の透明感加筆 (約4分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px (主線エッジ吸着良好)",
            "hair_loss": "なし (前髪束が綺麗に保持)",
            "occlusion": "なし",
            "manual_edit_required": "涙の半透明部のマスク階調微調整 (約1分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし (Dilation 15pxで前髪全域カバー)",
            "occlusion": "なし",
            "manual_edit_required": "涙の半透明ハイライト保持 (約1分)"
        }
    },
    {
        "id": "panel_03_fine_hair_emi",
        "title": "細い髪・エミ（縦長初登場・街灯逆光）",
        "category": "fine_hair",
        "full_resolution": "2528x1696",
        "sam2_defects": {
            "fringe_px": "2-4 px (逆光で散る毛束の隙間に夜空黒ベタがべったり残留)",
            "hair_loss": "外側に広がる極細飛び毛が切除され欠損",
            "occlusion": "なし",
            "manual_edit_required": "髪の毛先束の隙間の黒ベタ消しゴム除去 (約6分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px (極細毛先まで主線抽出)",
            "hair_loss": "極小 (ごく微細な1px未満の飛び毛の一部が薄まる)",
            "occlusion": "なし",
            "manual_edit_required": "ほぼ不要 (約1分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "Dilation 15px外に飛び出た最外郭の細い髪先が約1.2%欠損 (Dilation 45pxで解消可能)",
            "occlusion": "なし",
            "manual_edit_required": "最外郭の毛先の復元または境界微調整 (約1.5分)"
        }
    },
    {
        "id": "panel_04_action_hair_emi",
        "title": "細い髪・激しい追走アクション",
        "category": "fine_hair_action",
        "full_resolution": "2048x2048",
        "sam2_defects": {
            "fringe_px": "2-5 px (スピード線と髪の交差部分でスピード線がマスクに混入)",
            "hair_loss": "なびく髪束の先端が背景スピード線と同化して切断",
            "occlusion": "なし",
            "manual_edit_required": "スピード線の消去、切断毛先のペン入れ修正 (約7分)"
        },
        "anime_seg_defects": {
            "fringe_px": "1-2 px (スピード線の一部を髪と誤認して拾う)",
            "hair_loss": "低",
            "occlusion": "なし",
            "manual_edit_required": "混入したスピード線の消しゴム除去 (約2分)"
        },
        "hybrid_defects": {
            "fringe_px": "1 px",
            "hair_loss": "SAMがスピード線を外すため、毛先の最外周で一部欠損発生",
            "occlusion": "なし",
            "manual_edit_required": "髪先の外周エッジ確認とスピード線境界修正 (約2分)"
        }
    },
    {
        "id": "panel_05_multi_students",
        "title": "複数人物・新入生歓迎会（学生Aと友人）",
        "category": "multi_person",
        "full_resolution": "2400x1792",
        "sam2_defects": {
            "fringe_px": "1-3 px (居酒屋の背景手書きガヤ・机の境界残り)",
            "hair_loss": "低",
            "occlusion": "学生Aと友人の肩が接触。個別Bboxで肩の境界が分離可能",
            "manual_edit_required": "机・グラスの境界消去 (約3分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "【致命的】2人の人物が完全に結合した1つのマスクとなり、個別分離不能",
            "manual_edit_required": "別人物の手動投げ縄切り離し・消去 (約8分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "肩の接触部でSAMのBbox分離を活用し、各人物の個別抽出に成功",
            "manual_edit_required": "肩接触部の境界微小クリーンナップ (約1分)"
        }
    },
    {
        "id": "panel_06_multi_emi_nagi",
        "title": "複数人物・対峙（エミと凪）",
        "category": "multi_person",
        "full_resolution": "1760x2372",
        "sam2_defects": {
            "fringe_px": "1-2 px (路地の夜背景残り)",
            "hair_loss": "低",
            "occlusion": "エミと凪は空間的に分離。個別Bboxで完全独立分離",
            "manual_edit_required": "エミのコート外周のトーン消去 (約3分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "【致命的】エミと凪が1枚のマスクに一体化。個別配置不可",
            "manual_edit_required": "中央で片方の人物を完全に手動消去 (約5分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "エミ単体、凪単体の独立透過PNGが正確に生成完了",
            "manual_edit_required": "ほぼ不要 (約30秒)"
        }
    },
    {
        "id": "panel_07_overlap_scissors",
        "title": "重なり・壁ドンと巨大剪刀（小物の帰属）",
        "category": "overlap_prop",
        "full_resolution": "2528x1696",
        "sam2_defects": {
            "fringe_px": "2-3 px (壁のトーン、凪の首筋の影)",
            "hair_loss": "中",
            "occlusion": "巨大剪刀はエミのマスクに帰属。凪の首は剪刀の刃で遮断されオクルージョン欠損",
            "manual_edit_required": "剪刀の金属エッジ・トーンの修正 (約5分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "エミ、凪、剪刀の3者が完全に1枚に結合。個別分離不能",
            "manual_edit_required": "剪刀と凪の切り分け手動作業 (約10分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "低",
            "occlusion": "【要手修正】剪刀はエミに帰属するが、凪側は首筋が剪刀でえぐられた形状で残る（未復元）",
            "manual_edit_required": "凪の隠れた首筋の加筆補完、またはエミ側と重ねて使用前提 (約4分)"
        }
    },
    {
        "id": "panel_08_overlap_carry",
        "title": "重なり・気絶した澪を抱きかかえるエミ",
        "category": "overlap_characters",
        "full_resolution": "1200x896",
        "sam2_defects": {
            "fringe_px": "2-4 px (暗い路地裏の滲み)",
            "hair_loss": "中",
            "occlusion": "【完全オクルージョン】澪の胴体はエミの腕で遮断。エミの腹部は澪で遮断。重なり54,094px",
            "manual_edit_required": "重なり部の境界調整 (約6分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "【一体化】2名が完全に結合。個別人物としては切り出せない",
            "manual_edit_required": "エミと澪の切り分け (手動では境界が極めて困難、約12分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "低",
            "occlusion": "【重要】個別マスクは生成できるが、澪の胴体にはエミの腕の形の穴があく。隠れた身体は未復元",
            "manual_edit_required": "個別キャラクターとして動かすにはインペインティング加筆が必須 (約8分)"
        }
    },
    {
        "id": "panel_09_color_match_dark",
        "title": "背景色一致・暗い夜道と黒コート",
        "category": "color_match_dark",
        "full_resolution": "2202x1920",
        "sam2_defects": {
            "fringe_px": "2-4 px (黒コートと夜背景がコントラスト不足で背景に誤侵入)",
            "hair_loss": "コート裾の形状が一部背景と同化",
            "occlusion": "なし",
            "manual_edit_required": "コート外周の夜背景消去 (約5分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px (インク主線を見分けてコート輪郭を正確に捕捉)",
            "hair_loss": "なし",
            "occlusion": "なし",
            "manual_edit_required": "ほぼ不要 (約1分)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "なし",
            "manual_edit_required": "コート裾のごく一部の境界確認 (約1分)"
        }
    },
    {
        "id": "panel_10_color_match_white",
        "title": "背景色一致・白い余白と肌・服",
        "category": "color_match_white",
        "full_resolution": "2400x1792",
        "sam2_defects": {
            "fringe_px": "1-2 px (白い余白との境界で服のハイライトが抜けて穴あき)",
            "hair_loss": "低",
            "occlusion": "なし",
            "manual_edit_required": "服の穴あき塗りつぶし、境界クリーンナップ (約4分)"
        },
        "anime_seg_defects": {
            "fringe_px": "0-1 px (主線内側を白服でもしっかり前景判定)",
            "hair_loss": "なし",
            "occlusion": "なし",
            "manual_edit_required": "ほぼ不要 (約30秒)"
        },
        "hybrid_defects": {
            "fringe_px": "0-1 px",
            "hair_loss": "なし",
            "occlusion": "なし",
            "manual_edit_required": "服のハイライト境界の確認 (約1分)"
        }
    }
]

out_defects_json = AUDIT_DIR / "defects_and_edits.json"
with open(out_defects_json, "w", encoding="utf-8") as f:
    json.dump(defects_catalog, f, ensure_ascii=False, indent=2)

print(f"Defects and edits recorded for all 10 panels. Saved to {out_defects_json}")
