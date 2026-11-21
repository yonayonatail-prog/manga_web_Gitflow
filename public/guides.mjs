import { buildReferencePromptGuidance } from '../shared/reference-assets.mjs';

export const TUTORIAL_STEPS=[
  {
    kicker:'STEP 1 · まずは短く',
    title:'1ページの小さな物語から始める',
    body:'最初のゴールは、1ページ・4コマの完成です。壮大な設定より「誰が、どこで、何を迷い、最後にどうなるか」を一文にします。',
    points:['アイデアを一文にする','登場人物は1〜2人に絞る','4コマ目に余韻か変化を置く'],
    action:'idea'
  },
  {
    kicker:'STEP 2 · 絵の前に設計',
    title:'コマを選び、絵の指示を用意する',
    body:'コマごとに人物・表情・ポーズ・距離・背景を決めます。「画像用の指示をコピー」を使えば、GeminiやGPTへそのまま渡せます。',
    points:['前後のコマとのつながりを確認','台詞・吹き出し・枠は画像に入れない','生成した画像はあとから差し替え可能'],
    action:'direction'
  },
  {
    kicker:'STEP 3 · 素材を入れる',
    title:'外部AIで作った画像を取り込む',
    body:'Geminiで作った背景込みJPGは「かんたん貼り付け」で完成コマとして使えます。人物や背景を個別に直したい場合は、透過PNG／WebP／GIFを「あとから編集」で取り込みます。',
    points:['かんたん貼り付けはJPGも使用可能','台詞・吹き出し・枠は画像に入れない','個別編集には背景透明の人物素材を使う'],
    action:'asset'
  },
  {
    kicker:'STEP 4 · 漫画にする',
    title:'台詞と吹き出しを整える',
    body:'台詞は画像ではなく作品データとして保持されます。文章を直し、縦書き・吹き出しの種類を選び、プレビュー上で位置を動かします。',
    points:['ルビは「｜漢字《かんじ》」','吹き出しはドラッグで移動','画像を作り直さず台詞だけ直せる'],
    action:'dialogue'
  },
  {
    kicker:'STEP 5 · 読者の目で確認',
    title:'日本語と英語を読み比べる',
    body:'英語は原文と別に保存されます。直訳よりも、話者の口調と吹き出しに収まる長さを優先します。「漫画を読む」で言語を切り替えて確認します。',
    points:['原文は残したまま翻訳','短く自然な台詞を優先','縦スクロールでも確認'],
    action:'reader'
  },
  {
    kicker:'STEP 6 · 完成',
    title:'保存して、変更を反映して、書き出す',
    body:'まず保存ポイントを作り、次に変更を作品へ反映します。最後にWeb漫画を書き出せば、画像・台詞・言語切り替えを含む作品を持ち出せます。',
    points:['保存ポイントから以前の状態へ戻せる','変更した部分だけが更新される','書き出し前にリーダーで最終確認'],
    action:'finish'
  }
];

export const BEGINNER_GUIDES=[
  {
    id:'first-manga',number:'01',title:'まず漫画を作る',summary:'1ページの短い作品を完成させる最短ルート。',
    paragraphs:['最初から長編を作らず、1ページ・4コマを目標にします。各コマを選ぶと右側に編集項目が表示されます。人物と吹き出しはプレビュー上でも動かせます。','編集したら「保存ポイントを作る」、続けて「変更を反映」。最後に「漫画を読む」で読者と同じ見え方を確認します。'],
    checklist:['コマの順番と見せ場を決める','各コマの絵を用意する','台詞と吹き出しを整える','読む画面で確認し、書き出す'],
    callout:'最初の成功条件は「理想の絵」ではなく「最後まで読める1ページ」です。'
  },
  {
    id:'brainstorm',number:'02',title:'AIと壁打ちする',summary:'無料版のGeminiやGPTへ渡せる依頼文を作る。',
    paragraphs:['このサービスにAIチャットを接続しなくても、依頼文をコピーして外部AIと相談できます。返答は確定稿ではなく、採用・書き直し・保留・削除を選ぶための素材として扱います。','個人情報や未公開情報を外部サービスへ送る場合は、利用するサービスの規約を確認してください。'],
    checklist:['物語の核を一文で書く','登場人物と読後感を伝える','1ページ4コマの案を複数出してもらう','気に入った案だけを作品へ移す'],
    template:'brainstorm'
  },
  {
    id:'script',number:'03',title:'台本を作る',summary:'アイデアを人物・場面・コマへ分ける。',
    paragraphs:['各コマには「このコマで何が変わるか」を一つだけ置きます。演出意図、登場人物、表情、ポーズ、台詞を順に決めると迷いません。','AIの返答をそのまま採用せず、口調と情報量を整えます。吹き出し一つの台詞は、声に出して一息で読める長さが目安です。'],
    checklist:['話者が誰か分かる','前のコマから感情が一段進む','絵だけでも状況が読める','最後のコマに変化か余韻がある']
  },
  {
    id:'images',number:'04',title:'コマごとの画像を用意する',summary:'プロンプト職人にならず、必要情報をまとめる。',
    paragraphs:['「演出」タブの「画像用の指示をコピー」は、キャラクターの外見、服装、表情、ポーズ、カメラ距離、背景、前後の連続性、画像サイズをまとめます。','Gemini用は背景込みJPGの完成コマ、詳細／GPT用は背景透明の人物素材です。どちらも台詞・吹き出し・コマ枠は画像へ入れず、アプリ側で編集します。'],
    checklist:['Gemini用は背景込みJPGで保存','詳細／GPT用は透過PNGで保存','台詞・文字・吹き出し・枠を除外する','用途に合う取り込み方法を選ぶ'],
    template:'panel'
  },
  {
    id:'dialogue',number:'05',title:'台詞・吹き出しを整える',summary:'絵を作り直さず、漫画として読みやすくする。',
    paragraphs:['「台詞」タブでは日本語、縦書き／横書き、会話／思考／ナレーションを設定できます。吹き出しはプレビューでドラッグし、顔・視線・重要な小物を隠さない場所へ置きます。','ルビは「｜漢字《かんじ》」の形式で入力します。台詞は画像に焼き込まれないため、後から何度でも直せます。'],
    checklist:['読む順番が自然','誰の台詞か迷わない','顔や手を隠していない','小さな画面でも読める']
  },
  {
    id:'translate',number:'06',title:'英訳する',summary:'作品の文脈と吹き出しの大きさを守る。',
    paragraphs:['翻訳では、話者の年齢・性格・関係性・敬語の距離感を先に伝えます。直訳と自然訳を比べ、最後に吹き出しへ収まる短い版を作ります。','「台詞」タブのEnglish欄へ保存すると、日本語は消えません。「漫画を読む」で日本語／Englishを切り替えられます。'],
    checklist:['話者らしい口調','固有名詞が統一されている','意味を落とさず短い','リーダーで実際の改行を確認']
  },
  {
    id:'read-export',number:'07',title:'読む・書き出す',summary:'公開前に読者の流れで最終確認する。',
    paragraphs:['「漫画を読む」でページ表示と縦スクロールを確認します。言語切り替え、台詞表示、スマートフォン幅での読みやすさも確認します。','書き出しにはWeb漫画、使用画像、作品データが含まれます。未保存・未反映の変更がある場合は、先に画面の案内に従ってください。'],
    checklist:['日本語と英語の両方を確認','台詞が顔に重ならない','最後までスクロールできる','保存と変更の反映が完了している']
  },
  {
    id:'advanced',number:'08',title:'詳細設定',summary:'必要になったときだけ、制作の仕組みを見る。',
    paragraphs:['歯車から「仕組みを見ながら作りたい」へ切り替えると、作品データ、保存履歴、反映工程、接続設定を表示します。いつでもかんたん表示へ戻せます。','素材を保護すると、その人物画像は再生成の対象から外れます。台詞や配置だけを直しても画像生成は行われません。'],
    checklist:['詳細表示は必要なときだけ使う','確定した素材は保護する','保存履歴には意図が分かる名前を付ける','接続情報に秘密鍵を直接書かない']
  }
];

export const TECH_GUIDES=[
  {
    id:'source',number:'T1',title:'作品データと保存履歴',summary:'唯一の正本と、不変のローカルスナップショット。',
    paragraphs:['正本は master/script.json です。Studioの保存ポイントは .manga/revisions/ に正本と完了済みmanifestのスナップショットを作ります。これはリポジトリのGit commitとは独立しています。','Planner、ComfyUI、build配下の派生物は正本を上書きしません。復元も過去を変更せず、新しい保存ポイントとして記録されます。'],
    code:'master/script.json        # canonical source\n.manga/revisions/<id>/  # immutable source + manifest snapshot\nbuild/                    # disposable derivation'
  },
  {
    id:'dependency-graph',number:'T2',title:'依存グラフと差分反映',summary:'変更された入力から下流だけを更新する。',
    paragraphs:['Pythonの依存グラフがキャッシュ判断を所有します。基本グラフは script → visual → raw → line → segment と、独立した background / layout / text / web、最後の render です。','台詞だけの変更は text → render、配置だけなら layout → render、Web演出だけなら web → render、線幅だけなら line → segment → render です。UIからの差分表示は補助であり、最終判断はPython側が行います。'],
    code:'dialogue change → text → render\nlayout change   → layout → render\nmotion/effects  → web → render\nline width      → line → segment → render'
  },
  {
    id:'asset-contract',number:'T3',title:'素材の契約と保護',summary:'人物・背景・文字を分離して再編集性を守る。',
    paragraphs:['詳細編集では人物前景を塗りのあるRGBA PNG、マスクとprovenance metadataを別成果物として保持します。生成画像には台詞、吹き出し、コマ枠を含めません。layers[]には背景と複数の人物を置けます。','Geminiの完成コマは background.composite: true の画像として保持し、人物・効果レイヤーを重ねません。どちらの経路でも台詞、吹き出し、効果音はrendererが所有します。asset.locked は人物生成チェーンへの視覚依存を切り、force実行でも保持されます。'],
    code:'layers: background + character[] RGBA\nmotion/effects: optional preset arrays\nsfx / balloons / borders: renderer-owned\nasset.locked: survives regeneration'
  },
  {
    id:'schema',number:'T4',title:'JSON・スキーマ・バリデーション',summary:'契約変更は共有validatorとschemaを同時に更新する。',
    paragraphs:['schema_version 1.0 の作品データは shared/model.mjs と schemas/ の双方で管理します。契約を変える場合は両者とfixtureを同時に更新してください。','UIでJSONを反映する前とサーバーで保存する前の両方で検証されます。外部の台本変換やPlannerは、新しい正本を明示的に保存するまで canonical source を変更しません。'],
    code:'npm run check\npython build.py master/script.json --validate'
  },
  {
    id:'comfy',number:'T5',title:'ComfyUI・Planner',summary:'実生成は明示設定し、失敗をmockへ隠さない。',
    paragraphs:['ComfyUI workflowはAPI Export形式です。bindingsで正本の値をノード入力へ渡し、outputsで保存ノードを指定します。PlannerはOpenAI互換のllama.cpp / SGLangへ接続できます。','real modeでは不足ノード・モデル・失敗ジョブをエラーとして報告します。自動でmockへフォールバックしません。Plannerのkey_envには環境変数名だけを書き、APIキー本体はJSONやworkflowへ保存しません。'],
    code:'python build.py master/script.json --config config/local.json\npython build.py master/script.json --panel p001_03 --from line'
  },
  {
    id:'runpod',number:'T6',title:'RunPod運用',summary:'自動生成を使う詳細ルート。',
    paragraphs:['DockerイメージではStudioを4173、ComfyUIを8188で公開します。Network Volumeは /workspace にマウントし、モデル、プロジェクト、キャッシュ、履歴を永続化します。','PlannerをCPU llama.cppで動かす場合は画像生成VRAMと競合しませんが、GGUFを収容するRAMが必要です。GPU Plannerを使う場合は別SGLang/llama.cppへ接続します。'],
    code:'MANGA_MODE=mock|comfy\nPLANNER_ENGINE=external|llama\nPLANNER_KEY_ENV=<environment variable name>'
  },
  {
    id:'verification',number:'T7',title:'検証と障害調査',summary:'mockは完全オフライン、realは明示的に失敗する。',
    paragraphs:['mock modeはGPU、Planner、ComfyUI、ネットワークを必要としません。pipeline変更ではNodeテストとcheckを実行します。','途中失敗でも完了工程は保存されます。再実行前に build/events.jsonl とstatus、ComfyUIのhistory/queueを確認し、同じprompt_idの二重投入を避けてください。'],
    code:'npm test\nnpm run check\npython build.py master/script.json --mock --plan'
  }
];

export function createBrainstormPrompt(master){
  const characters=(master.characters??[]).map(c=>`${c.name}：${c.prompt}`).join('\n')||'未定';
  return `あなたは漫画編集者です。次の作品を、1ページ4コマで最後まで読める短い漫画に整理してください。\n\n作品タイトル：${master.title}\n登場人物：\n${characters}\n現在の方向性：${master.subtitle??'未定'}\n\n次の形式で3案ください。\n1. 一文のあらすじ\n2. 各コマで起きること（1〜4）\n3. 各コマの話者と短い台詞\n4. 最後のコマに残る感情\n\n設定を勝手に確定せず、曖昧な点は質問してください。画像は作らず、漫画の構成だけを提案してください。`;
}

export function createPanelPrompt(master,page,panel,format='detailed',options={}){
  const targetScope=options?.targetScope==='character'?'character':'panel';
  const targetCharId=targetScope==='character'&&options?.characterId?options.characterId:panel.visual.character;
  const character=master.characters?.find(c=>c.id===targetCharId);
  const index=page.panels.indexOf(panel),previous=page.panels[index-1],next=page.panels[index+1];
  const shots={wide:'ロングショット',medium:'ミディアムショット',closeup:'クローズアップ',extreme_closeup:'表情の極端なアップ'};
  const continuity=[previous&&`前のコマ：${previous.direction}`,next&&`次のコマ：${next.direction}`].filter(Boolean).join('\n')||'単独のコマ';
  const refGuidance=buildReferencePromptGuidance(panel,{
    targetScope,
    characterId:options?.characterId??targetCharId,
    layerId:options?.layerId??null
  });
  const refSuffix=refGuidance?`\n\n${refGuidance}`:'';
  const targetBanner=targetScope==='character'
    ?`\n※生成対象は人物「${character?.name??targetCharId}」(${targetCharId})単体の透明背景レイヤーです。3Dプリビズと手描きラフの位置・カメラパースを厳密に保ちつつ、他人物や背景は描かず当該人物のみを仕上げてください。`
    :'';
  const provider=format==='gemini'?'Geminiで画像を生成してください。':format==='gpt'?'GPTの画像生成で作成してください。':'';
  const core=`${character?.name??targetCharId}。${character?.prompt??''} ${panel.visual.pose}。表情は${panel.visual.expression}。${shots[panel.visual.shot]??panel.visual.shot}。${panel.direction}。背景は${panel.background.prompt??panel.background.type}。${panel.visual.prompt}`;
  if(format==='gemini'&&targetScope!=='character')return `${provider}\n漫画の1コマとして、そのまま使える背景込みの完成画像を作ってください。\n\n【人物】\n${character?.name??targetCharId}：${character?.prompt??'外見設定を維持'}\n服装・外見は前後のコマと同一。\n\n【演技と画角】\n表情：${panel.visual.expression}\nポーズ：${panel.visual.pose}\nカメラ：${shots[panel.visual.shot]??panel.visual.shot}\n演出：${panel.direction}\n追加指示：${panel.visual.prompt}\n\n【背景】\n${panel.background.prompt??panel.background.type}\n作品全体：${master.style?.visual??'漫画調'}\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。\n\n【連続性】\n${continuity}${refSuffix}\n\n【出力形式・必須】\n${panel.visual.width}×${panel.visual.height}px。背景込み・透過不要のJPEG／JPG画像として出力する。\n台詞、文字、ルビ、吹き出し、効果音、コマ枠、ページ番号は絶対に描かない。余白に文字を書かない。`;
  const outputRule='背景は完全に透明にし、透過アルファチャンネルを保持したPNG（RGBA）ファイルで出力する。JPEG／JPGは透明情報を持てないため使用しない。WebP／GIFを使う場合も透明情報を必ず保持する。';
  if(format==='short')return `${core}${targetBanner}${refGuidance?`\n${refGuidance}`:''}\n${panel.visual.width}×${panel.visual.height}px。${outputRule} 台詞、文字、吹き出し、コマ枠なし。`;
  return `${provider}\n漫画の1コマ用の編集可能な人物素材です。${targetBanner}\n\n【人物】\n${character?.name??targetCharId}：${character?.prompt??'外見設定を維持'}\n服装・外見は前後のコマと同一。\n\n【演技と画角】\n表情：${panel.visual.expression}\nポーズ：${panel.visual.pose}\nカメラ：${shots[panel.visual.shot]??panel.visual.shot}\n演出：${panel.direction}\n追加指示：${panel.visual.prompt}\n\n【背景・雰囲気の参考】\n${panel.background.prompt??panel.background.type}\n作品全体：${master.style?.visual??'漫画調'}\nこの背景情報は照明・色・雰囲気の参考にだけ使い、背景そのものは描かない。\n\n【連続性】\n${continuity}${refSuffix}\n\n【出力形式・必須】\n${panel.visual.width}×${panel.visual.height}px。人物は塗りのある前景として明瞭に。${outputRule}\n台詞、文字、ルビ、吹き出し、効果音、コマ枠、ページ番号は絶対に描かない。`;
}
