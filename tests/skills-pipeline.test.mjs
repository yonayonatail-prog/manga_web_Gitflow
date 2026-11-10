import test from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { BALLOON_SHAPES, TAIL_STYLES, validateMaster } from '../shared/model.mjs';

function pythonBin() {
  const bundled = process.env.USERPROFILE && join(process.env.USERPROFILE, '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe');
  return process.env.PYTHON ?? (bundled && existsSync(bundled) ? bundled : process.platform === 'win32' ? 'python' : 'python3');
}

const PYTHON = pythonBin();

test('skills/manga-name と skills/manga-novel-to-script のスキーマ・変換・バリデーションが連結動作する', async () => {
  const nameSchema = JSON.parse(await readFile(new URL('../skills/manga-name/schema/page-name.schema.json', import.meta.url), 'utf8'));
  const scriptSchema = JSON.parse(await readFile(new URL('../skills/manga-novel-to-script/schema/novel-script.schema.json', import.meta.url), 'utf8'));
  assert.equal(nameSchema.title, 'Manga Page Extraction (Page-level Story + Visual + Ratio Contract)');
  assert.equal(scriptSchema.title, 'Japanese Manga Script (from Novel / Prose)');

  const dir = await mkdtemp(join(tmpdir(), 'manga-skills-pipe-'));
  try {
    // 1. manga-name: オリジナルの合成データで validate_name.py と export_outputs.py を検証
    const pageNameSample = {
      page: 1,
      source: 'sample_p01.png',
      read_direction: 'rtl',
      context_before: '放課後の教室。主人公Aが相談を持ちかけようとしている。',
      story_position: {
        beat: 'inciting',
        summary: '切り出せない空気が緊張を作る',
        page_end_hook: '返事を待つ沈黙で次ページへ'
      },
      page_flow_note: '上段の引きから下段の表情アップへ寄せる',
      panels: [
        {
          panel: 1,
          story_role: '状況と緊張の提示',
          rect_ratio: [0.0, 0.0, 1.0, 0.45],
          area_ratio: 0.45,
          visual: {
            shot: 'wide',
            angle: 'eye',
            characters: [{ id: 'a', name: 'A', appearance: '学生服の少女', pose: '窓際に立つ', expression: 'ためらい' }],
            background: '夕日の差す教室',
            effects: ['screentone'],
            visual_prompt_hint: 'wide shot of a schoolgirl standing by a sunlit classroom window, hesitant expression, monochrome manga'
          },
          dialogue: [
            { order: 1, speaker: 'a', type: 'speech', text: 'あの…少しだけいい？', direction: 'vertical', balloon_shape: 'ellipse', balloon_ratio: [0.72, 0.1, 0.18, 0.55] },
            { order: 2, speaker: 'a', type: 'thought', text: '心臓がうるさい！', direction: 'vertical', balloon_shape: 'burst', tail_style: 'zigzag', balloon_ratio: [0.1, 0.12, 0.22, 0.45] }
          ],
          sfx: [{ text: 'シーン', style_hint: 'light', placement_note: '中央上' }],
          direction: 'ためらいを示すため余白を広めに取る',
          confidence: 0.92
        }
      ]
    };

    const pageNameFile = join(dir, 'page_name.json');
    await writeFile(pageNameFile, JSON.stringify(pageNameSample, null, 2), 'utf8');

    const valName = spawnSync(PYTHON, ['skills/manga-name/scripts/validate_name.py', pageNameFile], { encoding: 'utf8' });
    assert.equal(valName.status, 0, valName.stderr);
    assert.match(valName.stdout, /OK: pages=1 panels=1 dialogues=2/);

    const nameScriptMd = join(dir, 'extracted_script.md');
    const nameMasterJson = join(dir, 'extracted_master.json');
    const patternsYaml = join(dir, 'patterns.yaml');
    const expName = spawnSync(
      PYTHON,
      [
        'skills/manga-name/scripts/export_outputs.py',
        pageNameFile,
        '--title', '抽出テスト',
        '--script-out', nameScriptMd,
        '--master-out', nameMasterJson,
        '--patterns-out', patternsYaml
      ],
      { encoding: 'utf8' }
    );
    assert.equal(expName.status, 0, expName.stderr);
    const extractedMaster = JSON.parse(await readFile(nameMasterJson, 'utf8'));
    validateMaster(extractedMaster);
    assert.equal(extractedMaster.pages[0].panels[0].dialogue[0].balloon.shape, 'ellipse');
    assert.equal(extractedMaster.pages[0].panels[0].dialogue[0].balloon.tail, undefined);
    assert.equal(extractedMaster.pages[0].panels[0].dialogue[1].balloon.shape, 'burst');
    assert.equal(extractedMaster.pages[0].panels[0].dialogue[1].balloon.tail?.style, 'zigzag');
    const patternsText = await readFile(patternsYaml, 'utf8');
    assert.match(patternsText, /dialogue_tail_styles: \["none", "zigzag"\]/);

    // 2. manga-novel-to-script: suggest-patterns / validate / render-md / to-master-skeleton
    const sug = spawnSync(
      PYTHON,
      ['skills/manga-novel-to-script/scripts/script_tools.py', 'suggest-patterns', patternsYaml, '--beat', 'inciting'],
      { encoding: 'utf8' }
    );
    assert.equal(sug.status, 0, sug.stderr);
    assert.match(sug.stdout, /参考Page 1/);

    const novelScript = {
      schema_version: '1.0',
      title: '放課後の約束（テスト）',
      characters: [
        { id: 'haru', name: 'ハル', role: '主人公', appearance_jp: '黒髪ショートの高校生、ブレザー姿', personality_note: '控えめだが芯がある' },
        { id: 'minato', name: 'ミナト', role: '相手役', appearance_jp: '長身の高校生、少し疲れた目元', personality_note: 'ぶっきらぼうだが優しい' }
      ],
      pages: [
        {
          page: 1,
          scene_name: '夕方の渡り廊下',
          context_before: 'コンクール落選の結果を知った直後、ハルがミナトを呼び止めたところ。',
          story_position: { beat: 'inciting', summary: '言えない本音と距離感を提示する', page_end_hook: 'ミナトが立ち止まり振り返る' },
          pacing_note: '3コマで間を取りながら寄る',
          panels: [
            {
              panel: 1,
              story_role: '呼び止めと距離の提示',
              panel_scale: 'medium',
              visual_jp: {
                shot_hint: '引き',
                angle_hint: 'アイレベル',
                characters: [{ id: 'haru', pose_jp: '背中を向けた相手に手を伸ばしかけて止まる', expression_jp: '迷い・緊張' }],
                background_jp: '夕暮れの長い渡り廊下',
                effect_hint: 'トーン多め'
              },
              dialogue: [
                { order: 1, speaker: 'haru', type: 'speech', text: 'ねえ、少しだけ。', tone_hint: '小声・弱気' },
                { order: 2, speaker: 'narrator', type: 'narration', text: 'チャイムの残響だけが響いていた。', tone_hint: '回想のモノローグ' }
              ],
              sfx: [{ text: 'キーン…', nuance: '遠い残響' }],
              direction_intent: '背景を広めに取り、呼び止めるまでの気後れを出す'
            },
            {
              panel: 2,
              story_role: 'ミナトの反応',
              panel_scale: 'small',
              visual_jp: {
                shot_hint: 'バストアップ',
                characters: [{ id: 'minato', pose_jp: '肩越しに振り返る', expression_jp: '驚きつつも静か' }],
                background_jp: '窓の外の茜空'
              },
              dialogue: [{ order: 1, speaker: 'minato', type: 'speech', text: 'どうした？' }],
              sfx: [],
              direction_intent: '短い返答で次のコマの溜めを作る'
            },
            {
              panel: 3,
              story_role: '本心を隠す決意',
              panel_scale: 'large',
              visual_jp: {
                shot_hint: 'アップ',
                characters: [{ id: 'haru', pose_jp: '視線を逸らして微笑む', expression_jp: '強がりの微笑' }],
                background_jp: '逆光気味の廊下'
              },
              dialogue: [{ order: 1, speaker: 'haru', type: 'speech', text: 'ううん、また明日でいいや。', tone_hint: '丁寧だが本心を隠している' }],
              sfx: [],
              direction_intent: '大きな表情アップと軽い言葉の対比で切なさを残す'
            }
          ]
        },
        {
          page: 2,
          scene_name: '昇降口（5コマ・custom配列の検証用）',
          context_before: '廊下で本音を言えずに別れた翌朝。',
          story_position: { beat: 'escalation', summary: '連続説明への助言出力と5コマ配置を検証', page_end_hook: '下駄箱の手紙に気づく' },
          panels: [
            {
              panel: 1, story_role: '朝の状況', panel_scale: 'small',
              visual_jp: { shot_hint: '引き', characters: [{ id: 'haru', pose_jp: '登校する', expression_jp: '寝不足' }], background_jp: '校門' },
              dialogue: [{ order: 1, speaker: 'narrator', type: 'narration', text: '翌朝の空気は冷たかった。' }],
              sfx: [], direction_intent: '導入'
            },
            {
              panel: 2, story_role: '連続説明1', panel_scale: 'small',
              visual_jp: { shot_hint: 'バストアップ', characters: [{ id: 'haru', pose_jp: '靴を履き替える', expression_jp: 'ぼんやり' }], background_jp: '昇降口' },
              dialogue: [{ order: 1, speaker: 'narrator', type: 'narration', text: '一晩中眠れなかったのだ。' }],
              sfx: [], direction_intent: '連続説明テスト'
            },
            {
              panel: 3, story_role: '連続説明2', panel_scale: 'small',
              visual_jp: { shot_hint: '小物・風景', characters: [], background_jp: '下駄箱の白い封筒' },
              dialogue: [{ order: 1, speaker: 'narrator', type: 'narration', text: 'そこに見覚えのある封筒があった。' }],
              sfx: [], direction_intent: '認知負荷テスト用'
            },
            {
              panel: 4, story_role: '反応', panel_scale: 'medium',
              visual_jp: { shot_hint: 'アップ', characters: [{ id: 'haru', pose_jp: '目を見開く', expression_jp: '驚き' }], background_jp: '昇降口' },
              dialogue: [{ order: 1, speaker: 'haru', type: 'thought', text: 'これって…！', balloon_shape_hint: 'flash', tail_style_hint: 'none' }],
              sfx: [{ text: 'ドキッ' }], direction_intent: '驚き'
            },
            {
              panel: 5, story_role: '引き', panel_scale: 'large',
              visual_jp: { shot_hint: '超アップ', characters: [{ id: 'haru', pose_jp: '封筒を握りしめる', expression_jp: '決意' }], background_jp: '白背景' },
              dialogue: [{ order: 1, speaker: 'haru', type: 'speech', text: '行かなきゃ！', tone_hint: '絶叫' }],
              sfx: [], direction_intent: '引き'
            }
          ]
        }
      ]
    };

    const scriptFile = join(dir, 'novel_script.json');
    await writeFile(scriptFile, JSON.stringify(novelScript, null, 2), 'utf8');

    const valScript = spawnSync(PYTHON, ['skills/manga-novel-to-script/scripts/script_tools.py', 'validate', scriptFile], { encoding: 'utf8' });
    assert.equal(valScript.status, 0, valScript.stderr);
    assert.match(valScript.stdout, /OK: pages=2 panels=8/);
    assert.match(valScript.stderr, /\[ADVISORY\]/, '3 narration panels on page 2 should emit soft non-blocking advisory');

    const mdFile = join(dir, 'novel_script.md');
    const renMd = spawnSync(PYTHON, ['skills/manga-novel-to-script/scripts/script_tools.py', 'render-md', scriptFile, '--out', mdFile], { encoding: 'utf8' });
    assert.equal(renMd.status, 0, renMd.stderr);
    const mdText = await readFile(mdFile, 'utf8');
    assert.match(mdText, /放課後の約束/);
    assert.match(mdText, /前段までの状況/);
    assert.ok(!mdText.includes('visual_prompt_hint'), '日本語台本 Markdown には英語プロンプト指示を含めない');

    const skeletonFile = join(dir, 'master_skeleton.json');
    const toSkel = spawnSync(PYTHON, ['skills/manga-novel-to-script/scripts/script_tools.py', 'to-master-skeleton', scriptFile, '--out', skeletonFile], { encoding: 'utf8' });
    assert.equal(toSkel.status, 0, toSkel.stderr);

    const skeletonMaster = JSON.parse(await readFile(skeletonFile, 'utf8'));
    assert.doesNotThrow(() => validateMaster(skeletonMaster));
    assert.equal(skeletonMaster.pages[0].layout_id, '3step_emphasis');
    assert.equal(skeletonMaster.pages[1].layout_id, 'custom');
    assert.ok(skeletonMaster.pages[0].panels[2].dialogue[0].direction_note.includes('本心を隠している'));
    assert.equal(skeletonMaster.pages[0].panels[0].dialogue[0].balloon.shape, 'dashed');
    assert.equal(skeletonMaster.pages[0].panels[0].dialogue[1].balloon.shape, 'double_box');
    assert.equal(skeletonMaster.pages[1].panels[3].dialogue[0].balloon.shape, 'flash');
    assert.equal(skeletonMaster.pages[1].panels[3].dialogue[0].balloon.tail, undefined);
    assert.equal(skeletonMaster.pages[1].panels[4].dialogue[0].balloon.shape, 'burst');
    assert.equal(skeletonMaster.pages[1].panels[4].dialogue[0].balloon.tail?.style, 'zigzag');

    // build.py --validate でも正式に通過することを確認
    const buildVal = spawnSync(PYTHON, ['build.py', skeletonFile, '--validate'], { encoding: 'utf8' });
    assert.equal(buildVal.status, 0, buildVal.stderr);
    assert.match(buildVal.stdout, /Valid master pack/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('3スキルの吹き出し形状(11種)・しっぽ(5種)プリセットが shared/model.mjs と同期している', async () => {
  const canonicalShapes = BALLOON_SHAPES.filter((s) => s !== 'cloud');
  assert.equal(canonicalShapes.length, 11);
  assert.equal(TAIL_STYLES.length, 5);

  const nameSchema = JSON.parse(await readFile(new URL('../skills/manga-name/schema/page-name.schema.json', import.meta.url), 'utf8'));
  const scriptSchema = JSON.parse(await readFile(new URL('../skills/manga-novel-to-script/schema/novel-script.schema.json', import.meta.url), 'utf8'));
  const nameDlgProps = nameSchema.$defs.panel.properties.dialogue.items.properties;
  const scriptDlgProps = scriptSchema.$defs.panel.properties.dialogue.items.properties;

  assert.deepEqual(nameDlgProps.balloon_shape.enum, canonicalShapes);
  assert.deepEqual(nameDlgProps.tail_style.enum, TAIL_STYLES);
  assert.deepEqual(scriptDlgProps.balloon_shape_hint.enum, canonicalShapes);
  assert.deepEqual(scriptDlgProps.tail_style_hint.enum, TAIL_STYLES);

  const docPaths = [
    '../skills/manga-name/prompts/vl-page-to-name.md',
    '../skills/manga-name/scripts/validate_name.py',
    '../skills/manga-novel-to-script/prompts/novel-to-script.md',
    '../skills/manga-novel-to-script/scripts/script_tools.py',
    '../skills/manga-script-pack/SKILL.md'
  ];
  for (const rel of docPaths) {
    const text = await readFile(new URL(rel, import.meta.url), 'utf8');
    for (const shape of canonicalShapes) {
      assert.ok(text.includes(shape), `${rel} に balloon.shape "${shape}" の定義が不足しています`);
    }
    for (const tail of TAIL_STYLES) {
      assert.ok(text.includes(tail), `${rel} に tail.style "${tail}" の定義が不足しています`);
    }
  }
});

test('作風スキル(manga-style-surreal-gag)の隔離と明示オプトイン動作・拡張指標・非固有名詞を検証する', async () => {
  const refPath = new URL('../skills/manga-style-surreal-gag/references/comedy_7p_patterns.yaml', import.meta.url);
  const refText = await readFile(refPath, 'utf8');

  // 著作物の固有名詞や原典固有語が含まれないことを保護検証
  for (const forbidden of ['ジャガー', 'ピヨ彦', '清彦', 'ハナ公', 'ガリクソン', 'エイヤー', 'うすた']) {
    assert.ok(!refText.includes(forbidden), `抽象リファレンスに固有名詞 "${forbidden}" が混入しています`);
  }

  // 全14ページの集計指標・配列長・座標境界の整合性検証
  const verifyYaml = spawnSync(
    PYTHON,
    [
      '-c',
      [
        'import sys; sys.path.insert(0, "skills/manga-novel-to-script/scripts")',
        'from script_tools import parse_patterns_yaml',
        'pages = parse_patterns_yaml(open("skills/manga-style-surreal-gag/references/comedy_7p_patterns.yaml", encoding="utf-8").read())',
        'assert len(pages) == 14',
        'for p in pages:',
        '  ps = p["panels"]',
        '  assert p["panel_count"] == len(ps)',
        '  assert p["silent_panel_count"] == sum(1 for pn in ps if pn["is_silent"] is True)',
        '  assert p["dialogue_count"] == sum(len(pn["dialogue_char_counts"]) for pn in ps)',
        '  assert p["total_dialogue_chars"] == sum(sum(pn["dialogue_char_counts"]) for pn in ps)',
        '  areas = [pn["area_ratio"] for pn in ps]',
        '  assert p["max_panel_area_ratio"] == round(max(areas), 4)',
        '  assert p["min_panel_area_ratio"] == round(min(areas), 4)',
        '  assert p["max_to_min_area_ratio"] == round(max(areas)/min(areas), 2)',
        '  for pn in ps:',
        '    assert len(pn["dialogue_types"]) == len(pn["dialogue_shapes"]) == len(pn["dialogue_tail_styles"]) == len(pn["dialogue_char_counts"])',
        '    assert pn["is_silent"] == (len(pn["dialogue_types"]) == 0)',
      ].join('\n')
    ],
    { encoding: 'utf8' }
  );
  assert.equal(verifyYaml.status, 0, verifyYaml.stderr);

  // 未指定時は勝手にギャグ作風を混入させない（明示指定のみ許可）
  const sugNoStyle = spawnSync(
    PYTHON,
    ['skills/manga-novel-to-script/scripts/script_tools.py', 'suggest-patterns', '--beat', 'resolution'],
    { encoding: 'utf8' }
  );
  assert.notEqual(sugNoStyle.status, 0, 'パス・--style 未指定で勝手に作風パターンを適用してはいけません');
  assert.match(sugNoStyle.stderr, /\[PATTERN ERROR\]/);

  // --style surreal-gag を明示指定したときだけ専用作風リファレンスを引ける
  const sugStyle = spawnSync(
    PYTHON,
    ['skills/manga-novel-to-script/scripts/script_tools.py', 'suggest-patterns', '--style', 'surreal-gag', '--beat', 'resolution', '--limit', '2'],
    { encoding: 'utf8' }
  );
  assert.equal(sugStyle.status, 0, sugStyle.stderr);
  assert.match(sugStyle.stdout, /参考Page 7/);
  assert.match(sugStyle.stdout, /参考Page 14/);
  assert.match(sugStyle.stdout, /無言コマ=/);
  assert.match(sugStyle.stdout, /面積落差=/);
  assert.match(sugStyle.stdout, /\[無言\]/);

  // export_outputs.py が出力する新指標（silent_panel_count / is_silent / max_to_min_area_ratio）の往復確認
  const dir = await mkdtemp(join(tmpdir(), 'manga-patterns-ext-'));
  try {
    const pageSample = {
      page: 1,
      read_direction: 'rtl',
      context_before: '廊下のやり取りの直後。',
      story_position: { beat: 'comedic_turn', summary: '大ゴマと無言小コマの緩急' },
      page_flow_note: '右2小コマの溜めから左ぶち抜き無言キメへ落とす',
      panels: [
        {
          panel: 1,
          story_role: '焦りのツッコミ',
          rect_ratio: [0.55, 0.0, 0.45, 0.48],
          area_ratio: 0.216,
          visual: { shot: 'closeup', angle: 'eye', characters: [], background: '廊下', visual_prompt_hint: 'closeup shocked face, monochrome manga' },
          dialogue: [{ order: 1, speaker: 'unknown', type: 'thought', text: 'まずいぞ！', direction: 'vertical', balloon_shape: 'flash', tail_style: 'none', balloon_ratio: [0.5, 0.1, 0.4, 0.5] }],
          sfx: [],
          direction: 'ウニフラッシュで内心焦りを表現',
          confidence: 0.9
        },
        {
          panel: 2,
          story_role: '無言の視覚オチ',
          rect_ratio: [0.0, 0.0, 0.53, 1.0],
          area_ratio: 0.53,
          visual: { shot: 'wide', angle: 'low', characters: [], background: '白背景', visual_prompt_hint: 'dramatic silent reveal pose, monochrome manga' },
          dialogue: [],
          sfx: [{ text: 'ばばーん', style_hint: 'impact' }],
          direction: '無言の2段ぶち抜きキメ',
          confidence: 0.95
        }
      ]
    };
    const inFile = join(dir, 'page.json');
    const outPat = join(dir, 'patterns.yaml');
    await writeFile(inFile, JSON.stringify(pageSample, null, 2), 'utf8');

    const exp = spawnSync(PYTHON, ['skills/manga-name/scripts/export_outputs.py', inFile, '--patterns-out', outPat], { encoding: 'utf8' });
    assert.equal(exp.status, 0, exp.stderr);

    const patText = await readFile(outPat, 'utf8');
    assert.match(patText, /silent_panel_count: 1/);
    assert.match(patText, /max_to_min_area_ratio: 2\.45/);
    assert.match(patText, /is_silent: true/);

    const sug = spawnSync(PYTHON, ['skills/manga-novel-to-script/scripts/script_tools.py', 'suggest-patterns', outPat, '--beat', 'comedic_turn'], { encoding: 'utf8' });
    assert.equal(sug.status, 0, sug.stderr);
    assert.match(sug.stdout, /無言コマ=1/);
    assert.match(sug.stdout, /コマ2 \[無言\]/);

    // 焦り思考 -> flash 推定の確認
    const scriptSample = {
      schema_version: '1.0',
      title: '焦りテスト',
      characters: [{ id: 'hero', name: '主人公', appearance_jp: '黒髪' }],
      pages: [{
        page: 1,
        scene_name: '室内の隅',
        context_before: '隠れている状況',
        story_position: { beat: 'escalation', summary: '焦りの内心描写' },
        panels: [{
          panel: 1,
          story_role: '内心焦り',
          panel_scale: 'medium',
          visual_jp: { shot_hint: 'アップ', characters: [{ id: 'hero', pose_jp: '口を押さえる', expression_jp: '焦り' }], background_jp: '暗い個室' },
          dialogue: [{ order: 1, speaker: 'hero', type: 'thought', text: 'どうしよう！', tone_hint: '切迫した焦り' }],
          sfx: [],
          direction_intent: 'ウニフラッシュで焦りを出す'
        }]
      }]
    };
    const scFile = join(dir, 'script.json');
    const skFile = join(dir, 'skeleton.json');
    await writeFile(scFile, JSON.stringify(scriptSample, null, 2), 'utf8');
    const toSk = spawnSync(PYTHON, ['skills/manga-novel-to-script/scripts/script_tools.py', 'to-master-skeleton', scFile, '--out', skFile], { encoding: 'utf8' });
    assert.equal(toSk.status, 0, toSk.stderr);
    const sk = JSON.parse(await readFile(skFile, 'utf8'));
    assert.equal(sk.pages[0].panels[0].dialogue[0].balloon.shape, 'flash');
    assert.equal(sk.pages[0].panels[0].dialogue[0].balloon.tail, undefined);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
