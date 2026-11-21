import fs from 'fs';
import path from 'path';

const outDir = 'c:/works/manga_web_Gitflow/examples/kanzen_boheki/prompts';
if (!fs.existsSync(outDir)) {
  fs.mkdirSync(outDir, { recursive: true });
}

const panels = [
  {
    id: 'p001_01',
    page: '1ページ目（大ゴマ）',
    title: '深夜0時、言語崩壊したタイムライン',
    person: 'トオル：Japanese young man in early 20s, messy casual dark hair, casual t-shirt, relatable appearance, expressive exasperated eyes, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：bewildered and exasperated\nポーズ：sitting at computer desk in dark room, face illuminated from below by monitor, staring in disbelief\nカメラ：ミディアムショット\n演出：深夜0時05分、人気漫画の最新話配信直後。自室のPC前で画面を見つめるトオル。画面上のタイムラインは伏字や黒塗りバーで埋め尽くされている。\n追加指示：Foreground young man in t-shirt illuminated by PC screen light, dark bedroom background, no text, no balloons, no panel borders, no background baked into subject',
    background: 'dark modern bedroom at night, glowing computer monitor with abstract black bars and redacted lines, desk with mouse and keyboard\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '次のコマ：トオルがスマホで何気ない感想をツイートする。',
    aspect: '768×1024px'
  },
  {
    id: 'p002_01',
    page: '2ページ目・1コマ目',
    title: '「新技エグい」と感想ポスト',
    person: 'トオル：Japanese young man in early 20s, messy casual dark hair, casual t-shirt, relatable appearance, friendly casual smile, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：casual relaxed smile\nポーズ：sitting relaxed, holding smartphone with right hand, tapping screen with thumb\nカメラ：ミディアムショット\n演出：トオルがベッド脇でスマホを片手に、素直な好意的な感想を何気なく呟く。\n追加指示：Foreground young man sitting casually with smartphone, tapping thumb, no text, no balloons, no panel borders, no background baked into subject',
    background: 'cozy modern bedroom interior, bed edge, soft evening room lighting, screentone shading\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：PCの前で言語崩壊したTLに呆然とするトオル。\n次のコマ：自警団からの引用リポストが即座に着弾し、真顔で削除要求される。',
    aspect: '768×1024px'
  },
  {
    id: 'p002_02',
    page: '2ページ目・2コマ目',
    title: '自警団からの善意の凸',
    person: '自警団：Japanese young man in early 20s, neat short hair, round glasses with bright glare, wearing buttoned collared shirt, intense self-righteous expression, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：stern self-righteous glare, intense gaze through glasses\nポーズ：leaning forward aggressively toward viewer, pushing up spectacles with middle finger, stern posture\nカメラ：クローズアップ\n演出：自警団の過激派ファン。悪意はなく、未読者を守る純粋な正義感から、真顔で「新技の存在自体がネタバレ」と削除を迫る。\n追加指示：Foreground glasses young man leaning forward, glasses shining with light glare, self-righteous stern mouth, no text, no balloons, no panel borders, no background baked into subject',
    background: 'dramatic focus speed lines, dark intense tone background\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：トオルがスマホで感想を呟く。\n次のコマ：トオルがスマホを見つめたまま白目を剥いて固まる。',
    aspect: '768×1024px'
  },
  {
    id: 'p002_03',
    page: '2ページ目・3コマ目',
    title: '技の有無すらダメなのかよ',
    person: 'トオル：Japanese young man in early 20s, messy casual dark hair, casual t-shirt, blank shocked eyes, jaw slightly dropped, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：blank shocked expression, white blank eyes, deadpan disbelief\nポーズ：holding smartphone motionless in hand, frozen posture, comic cold sweat drop on temple\nカメラ：クローズアップ\n演出：あまりにも理不尽な善意の警告に、ツッコミすら追いつかず呆然と固まるトオル。\n追加指示：Foreground young man with blank stunned expression, cold sweat drop, holding phone still, no text, no balloons, no panel borders, no background baked into subject',
    background: 'vertical shock screentone lines, subtle gray tone gradient\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：自警団からの猛烈な削除要求。\n次のコマ：自警団が「マナー憲章（第14版）」を誇らしげに掲示する。',
    aspect: '768×1024px'
  },
  {
    id: 'p003_01',
    page: '3ページ目・1コマ目',
    title: 'マナー憲章（第14版）の掲示',
    person: '自警団：Japanese young man in early 20s, neat short hair, round glasses, wearing buttoned collared shirt, smug triumphant expression, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：proud and confident, smug triumphant smile\nポーズ：holding up a large printed manifesto document board with both hands, presenting it proudly\nカメラ：ミディアムショット\n演出：自警団が自主的に作成・更新し続ける長大な感想マナー憲章を堂々と誇示する。\n追加指示：Foreground glasses young man holding large manifesto document, proud smirk, no text, no balloons, no panel borders, no background baked into subject',
    background: 'abstract digital presentation backdrop, sparkling comic enthusiasm tones\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：呆然とするトオル。\n次のコマ：ガイドラインの異常な禁止条項のクローズアップ。',
    aspect: '768×1024px'
  },
  {
    id: 'p003_02',
    page: '3ページ目・2コマ目',
    title: '存在証明しか許されない憲章',
    person: '情景・文書：no humans, official regulation bulletin board, abstract rule document with heavily redacted censor bars, clean manga ink lineart',
    acting: '表情：なし（無機質）\n構図：厳格な規約文書のフラットな構図。箇条書きの黒い伏字バー、チェックボックス、厳めしい公的文書のようなレイアウト。\nカメラ：ワイド・ドキュメントショット\n演出：『キャラ名・固有名詞禁止』『感情表現禁止』『本日、紙面が存在した、という事実のみ投稿可能』という異常な規約の不気味さ。\n追加指示：Abstract document with heavy black censor lines, formal warning layout, no readable text, no balloons, no panel borders',
    background: 'pure white page, neat monochrome ruling lines and censored rectangular boxes\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery',
    continuity: '前のコマ：自警団がガイドラインを誇らしげに掲示。\n次のコマ：頭を抱えて激しくツッコミを入れるトオル。',
    aspect: '768×1024px'
  },
  {
    id: 'p003_03',
    page: '3ページ目・3コマ目',
    title: '存在証明か！？',
    person: 'トオル：Japanese young man in early 20s, messy casual dark hair, casual t-shirt, comically furious exasperation, wide open mouth shouting, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：extreme comedic exasperation, shouting with wide open mouth, bulging cartoon vein\nポーズ：grabbing his own hair with both hands, torso leaning forward aggressively in disbelief\nカメラ：クローズアップ\n演出：「『紙面が存在した』って何だよ！ 存在証明か！？」と全力でツッコミを入れる。\n追加指示：Foreground young man shouting holding his head in disbelief, dynamic comedic angry pose, no text, no balloons, no panel borders, no background baked into subject',
    background: 'explosive comic jagged action lines, dynamic radiating tone lines\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：規約文書のクローズアップ。\n次のコマ：雑誌公式アカウントによる通常の発売告知ツイート。',
    aspect: '768×1024px'
  },
  {
    id: 'p004_01',
    page: '4ページ目・1コマ目',
    title: '公式の表紙発売告知',
    person: '情景・グラフィック：heroic fantasy manga hero character displayed on promotional magazine cover graphic, bold anime illustration on book cover, clean manga ink lineart',
    acting: '構図：雑誌の公式アカウントによる通常の新刊発売告知ポスト。表紙を飾る主人公の勇ましいイラストカット。\nカメラ：ワイド・告知カット\n演出：公式側は至って普通のPR活動を行っている。\n追加指示：Promotional magazine cover layout with handsome heroic anime warrior figure, clean lineart, no readable text, no balloons, no panel borders',
    background: 'sleek digital social media announcement banner, clean modern layout, screentone shading\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery',
    continuity: '前のコマ：トオルの絶叫ツッコミ。\n次のコマ：自警団が「公式が表紙で生存ネタバレした」と猛抗議。',
    aspect: '768×1024px'
  },
  {
    id: 'p004_02',
    page: '4ページ目・2コマ目',
    title: '公式ブロック推奨運動',
    person: '自警団：Japanese young man in early 20s, neat short hair, round glasses, wearing collared shirt, apoplectic fury, furious wide mouth, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：extreme righteous anger, veins bulging on forehead, gritting teeth aggressively\nポーズ：holding smartphone furiously, tapping furiously with trembling index finger, shouting at phone\nカメラ：クローズアップ\n演出：「公式が表紙で生存ネタバレするな！ 配慮不足！ 公式をブロック推奨！」と正義の怒りを爆発させる。\n追加指示：Foreground furious young man with glasses, bulging forehead vein, shouting at phone in rage, no text, no balloons, no panel borders, no background baked into subject',
    background: 'fiery radiating jagged anger lines, intense dark screen tone\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：公式アカウントの通常表紙告知。\n次のコマ：トオルが虚無の目で肩を落とす。',
    aspect: '768×1024px'
  },
  {
    id: 'p004_03',
    page: '4ページ目・3コマ目',
    title: '公式ブロックしてどうすんだよ',
    person: 'トオル：Japanese young man in early 20s, messy casual dark hair, casual t-shirt, completely dead dry eyes, drooping shoulders, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：dry deadpan expression, tired dead eyes, slight sigh escaping mouth\nポーズ：sitting with slumping rounded shoulders, one hand limp on desk, staring into distance\nカメラ：クローズアップ\n演出：「公式をブロックしてどうすんだよ……」と乾いた呆れのため息。\n追加指示：Foreground young man with completely deadpan tired face, slumped posture, quiet sigh, no text, no balloons, no panel borders, no background baked into subject',
    background: 'quiet lonely gradient tone, empty muted room atmosphere\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：自警団の公式ブロック呼びかけ。\n次のコマ：誰も傷つかない完全無菌室が完成したナレーション。',
    aspect: '768×1024px'
  },
  {
    id: 'p005_01',
    page: '5ページ目・1コマ目',
    title: '完成した完全無菌室',
    person: '情景・空間：no humans, minimalist pure sterile white architectural digital landscape, perfectly straight grid lines, serene void, clean manga ink lineart',
    acting: '構図：見渡す限りの無菌室。不純物やノイズが一切存在しない、幾何学的で無機質なデジタル空間のパースペクティブ。\nカメラ：超ワイド・景観ショット\n演出：ナレーション「こうして、誰も傷つかない完璧な無菌室が完成した。」\n追加指示：Surreal minimalist sterile void with subtle grid flooring, soft clean lighting, serene emptiness, no text, no balloons, no panel borders',
    background: 'pure white and very light screentone gradients, sterile orderly space\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery',
    continuity: '前のコマ：トオルの乾いた呆れ。\n次のコマ：無機質な定型句だけが機械的に並ぶタイムライン。',
    aspect: '768×1024px'
  },
  {
    id: 'p005_02',
    page: '5ページ目・2コマ目',
    title: '「存在を確認」「合掌」のみのTL',
    person: '情景・UI：no humans, smartphone/PC feed showing series of identical minimalist message bubbles, identical robotic blank circular user avatars, clean manga ink lineart',
    acting: '構図：SNSタイムラインの整然とした画面。すべての投稿が全く同じ長さ、同じ記号的配置で並んでいる。\nカメラ：フラット・UIショット\n演出：『今週も存在を確認。紙面に感謝。』『合掌。存在を確認。』という死んだ定型句だけが複製される光景。\n追加指示：Clean modern smartphone messaging feed UI, identical neat rows of standardized speech bars, no readable text, no balloons, no panel borders',
    background: 'soft smartphone screen tone, subtle digital glow\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery',
    continuity: '前のコマ：無菌室の概念空間。\n次のコマ：合掌して喜ぶ自警団と、死んだ目で画面を見るトオル。',
    aspect: '768×1024px'
  },
  {
    id: 'p005_03',
    page: '5ページ目・3コマ目',
    title: '会話が成立してないだろ',
    person: '自警団＆トオル（ツーショット）：\n自警団：Japanese young man, round glasses, hands pressed together in pious prayer, serene ecstatic smile, holy tone aura\nトオル：Japanese young man, messy dark hair, slumped posture, dead tired eyes scrolling phone\nclean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '自警団：hands joined in reverent prayer, blissful glowing smile as if in paradise\nトオル：dry blank stare, mechanically flicking index finger on screen, totally disillusioned\nカメラ：ミディアムショット（2人のコントラスト）\n演出：自警団「これぞ誰も傷つかない理想郷……！」に対し、トオル「会話が一切成立してないだろ」。\n追加指示：Split contrast composition: blissful praying otaku on one side, dead-eyed bored young man on the other side, no text, no balloons, no panel borders, no background baked into subject',
    background: 'split background: warm glowing screentone behind jikeidan, dark muted shadow behind toru\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：死んだ定型句のタイムライン。\n次のコマ：数か月後。コンビニの雑誌コーナーで立ち読みするトオル。',
    aspect: '768×1024px'
  },
  {
    id: 'p006_01',
    page: '6ページ目・1コマ目',
    title: '数か月後、コンビニの立ち読み',
    person: 'トオル：Japanese young man in early 20s, messy dark hair, wearing light outdoor jacket over shirt, calm everyday expression, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：quiet everyday calm, casual neutral look\nポーズ：standing in convenience store aisle, holding thick weekly manga anthology open with both hands, flipping pages casually\nカメラ：ミディアムロングショット\n演出：【数か月後】のテロップ。昼休みのコンビニ。周囲には他の客や雑誌棚が並んでいる。\n追加指示：Foreground young man in jacket standing in convenience store aisle reading thick manga magazine, bright store lighting, no text, no balloons, no panel borders, no background baked into subject',
    background: 'bright convenience store interior, rows of magazine racks, snack shelves in distance, fluorescent lights\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：無菌室で会話が成立しないTL。\n次のコマ：開いた雑誌の目次。作品の掲載順が巻末近くまで沈んでいる。',
    aspect: '768×1024px'
  },
  {
    id: 'p006_02',
    page: '6ページ目・2コマ目',
    title: '沈没した掲載順（客観的事実）',
    person: 'トオルの両手＆雑誌目次：two masculine hands holding open thick printed weekly manga magazine, clean manga ink lineart',
    acting: '構図：雑誌の目次ページ（Table of Contents）のドキュメンタリー的クローズアップ。指先が最後から2番目の掲載タイトルの位置を静かに示している。\nカメラ：タイト・クローズアップ\n演出：因果関係を断定せず、かつて表紙・看板だった作品が巻末近くに掲載されている客観的現実のみを見せる。\n追加指示：Close-up of hands holding manga anthology contents page, printed table of contents list with serial title placed near very bottom of list, no readable text, no balloons, no panel borders',
    background: 'paper texture of printed weekly manga paper, fine screentone dots\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery',
    continuity: '前のコマ：コンビニで立ち読みするトオル。\n次のコマ：雑誌を棚に戻し、静かに独白するトオル。',
    aspect: '768×1024px'
  },
  {
    id: 'p006_03',
    page: '6ページ目・3コマ目',
    title: 'ずいぶん、後ろに来たな',
    person: 'トオル：Japanese young man in early 20s, messy dark hair, light outdoor jacket, quiet dry contemplative gaze, slight tilt of head, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：subtle quiet melancholy, dry reflective eyes looking slightly down\nポーズ：sliding thick manga magazine smoothly back into metal shelf rack, turning body slightly\nカメラ：ミディアムショット\n演出：「……ずいぶん、後ろに来たな。」とポツリと呟く。作者の主張や批判ではなく、ただ目の前の事実を受け止めている。\n追加指示：Foreground young man in jacket putting magazine back onto store rack, thoughtful quiet expression, side angle, no text, no balloons, no panel borders, no background baked into subject',
    background: 'convenience store glass window, daytime sunlight outside, metal magazine rack\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：目次ページの掲載順。\n次のコマ：少年時代の回想。ブラウン管テレビにかじりつく小学生たち。',
    aspect: '768×1024px'
  },
  {
    id: 'p007_01',
    page: '7ページ目・1コマ目',
    title: '【回想】ブラウン管テレビの夕方',
    person: 'トオル（少年）＆友人：\nトオル（少年）：10-year-old Japanese boy, short dark hair, energetic 2000s t-shirt and shorts, sitting on knees\n友人：10-year-old Japanese boy, spiky short hair, casual t-shirt\nclean manga ink lineart',
    acting: '表情：curious and absorbed, glowing eyes watching screen\nポーズ：sitting side by side on tatami mat, leaning forward intently watching old bulky CRT television\nカメラ：ワイド・レトロ室内ショット\n演出：2000年代初頭の実家の居間。夕方の柔らかな西日が差し込む中、夢中でアニメを見る子どもたち。\n追加指示：Two 10-year-old Japanese boys in nostalgic 2000s clothes sitting on tatami watching vintage CRT box television, warm evening light, no text, no balloons, no panel borders, no background baked into subject',
    background: 'nostalgic Japanese tatami living room in early 2000s, bulky CRT television on low TV stand, sliding shoji screen, evening sunlight screentone\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：コンビニの外で思いを馳せる大人のトオル。\n次のコマ：テレビに『城之内 死す』の次回予告が表示され、二人が大爆笑する。',
    aspect: '768×1024px'
  },
  {
    id: 'p007_02',
    page: '7ページ目・2コマ目',
    title: '『城之内 死す』で大爆笑',
    person: '友人＆トオル（少年）：\n10-year-old Japanese boys, rolling on tatami floor clutching their bellies, tears of laughter, wide open shouting smiles, clean manga ink lineart',
    acting: '表情：uncontrollable belly laughter, laughing tears in corners of eyes, energetic joy\nポーズ：one boy rolling on the floor holding his stomach, the other pointing wildly at the television screen laughing\nカメラ：ミディアムショット\n演出：テレビの次回予告にドカンと表示された『城之内 死す』のネタバレ予告に「死ぬんかい！」と腹を抱えて笑い転げる。\n追加指示：Two energetic boys rolling on tatami floor laughing hysterically, pointing at TV screen, pure comic joy, no text, no balloons, no panel borders, no background baked into subject',
    background: 'CRT TV screen with dynamic anime burst background graphic, dramatic comedic speed lines\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：テレビを見つめる少年たち。\n次のコマ：回想が明け、夜の街灯下でスマホを見つめる大人のトオル。',
    aspect: '768×1024px'
  },
  {
    id: 'p007_03',
    page: '7ページ目・3コマ目',
    title: '昔はタイトルで堂々と死んでたのになあ',
    person: 'トオル：Japanese young man in early 20s, messy dark hair, casual jacket, standing under street light, faint gentle nostalgic smile, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：subtle nostalgic smile, warm gentle eyes with a hint of irony\nポーズ：standing on night sidewalk outside convenience store, holding dark silent smartphone, looking down at screen\nカメラ：クローズアップ\n演出：回想が明け、現代へ。「……昔は、タイトルで堂々と死んでたのになあ。」と懐かしい思い出をポツリと独白する。\n追加指示：Foreground young man under overhead street lamp glow, looking at dark phone screen with fond lonely smile, night atmosphere, no text, no balloons, no panel borders, no background baked into subject',
    background: 'night urban street outside store, solitary street lamp cone of light, dark quiet background with soft bokeh tone\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：少年時代の『城之内 死す』爆笑回想。\n次のコマ：深夜0時、公式アカウントが「次号にて最終回」と重大発表。',
    aspect: '768×1024px'
  },
  {
    id: 'p008_01',
    page: '8ページ目・1コマ目',
    title: '公式の「次号、最終回」告知',
    person: '情景・重大告知バナー：formal corporate publisher digital announcement graphic, sharp geometric border frame, clean manga ink lineart',
    acting: '構図：深夜0時に投稿された公式アカウントの緊急告知カット。重々しい公式発表のグラフィック。\nカメラ：ワイド・告知カット\n演出：【重要なお知らせ】『星霜のレガリア』は次号にて最終回を迎えます。長らくのご愛読ありがとうございました。\n追加指示：Official publisher urgent announcement card graphic, formal black-and-white header layout, no readable text, no balloons, no panel borders',
    background: 'clean formal digital announcement background, dignified subtle tone pattern\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery',
    continuity: '前のコマ：夜の街灯下で思い出に浸るトオル。\n次のコマ：自警団が「最終回自体がネタバレだ」と発狂してキーボードを叩き割る。',
    aspect: '768×1024px'
  },
  {
    id: 'p008_02',
    page: '8ページ目・2コマ目',
    title: '最終回すらネタバレだァ！！',
    person: '自警団：Japanese young man in early 20s, round glasses askew, bloodshot wide eyes, veins throbbing all over forehead and neck, terrifying apocalyptic rage, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：apocalyptic manic fury, wide bloodshot eyes behind crooked glasses, bared teeth shouting spit flying\nポーズ：slamming both trembling fists down violently onto computer keyboard, keyboard keys flying into air\nカメラ：ダイナミック・クローズアップ（あおり）\n演出：「『最終回』という情報自体が結末を暗示する最悪のネタバレだ！！ 伏字にしろ！！ 『終わる』とすら言うなァ！！」と自爆発狂する。\n追加指示：Foreground manic furious young man smashing keyboard with both fists, flying keyboard keys, intense bulging veins, extreme cartoon rage, no text, no balloons, no panel borders, no background baked into subject',
    background: 'shattering glass impact lines, violent explosion action lines, heavy black lightning tones\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：公式の最終回告知。\n次のコマ：漆黒の暗闇で静止するトオル。完全な沈黙。',
    aspect: '768×1024px'
  },
  {
    id: 'p008_03',
    page: '8ページ目・3コマ目（終幕）',
    title: '完全防壁の沈黙（ラストカット）',
    person: 'トオル：Japanese young man in early 20s, messy dark hair, casual t-shirt, completely motionless, silhouette illuminated only by faint cold monitor light, unblinking eyes, clean manga ink lineart\n服装・外見は前後のコマと同一。',
    acting: '表情：utterly numb, completely silent unblinking stare, absolute stillness\nポーズ：sitting frozen in pitch-black room, staring at the monitor\nカメラ：引いたミディアムショット\n演出：漆黒の自室。画面には黒塗りの四角（████）だけが、誰にも読まれないまま無音で流れていく。ナレーション「完全防壁は、作品の呼吸すら遮断した。」\n追加指示：Foreground young man sitting perfectly still in dark room, faint light on face, surrounded by heavy black void, floating abstract solid black redacted bars, no text, no balloons, no panel borders, no background baked into subject',
    background: 'deep pitch black room void, faint rectangle glow from monitor, silent floating solid black censor rectangles\n作品全体：Japanese monochrome manga, crisp ink lineart, clean screentone, expressive characters, sharp lineart; no lettering, speech bubbles, or border lines baked into imagery\n人物と背景を自然になじませ、一枚の完成したコマ絵にする。',
    continuity: '前のコマ：自警団のキーボード粉砕発狂。\n（本編完）',
    aspect: '768×1024px'
  }
];

// 1. 各ファイル（p001_01.txt等）を保存
const allPromptsJson = [];

for (let i = 0; i < panels.length; i++) {
  const p = panels[i];
  const prevP = i > 0 ? panels[i - 1] : null;
  const nextP = i < panels.length - 1 ? panels[i + 1] : null;

  let continuityText = '';
  if (prevP) continuityText += `前のコマ：${prevP.title}（${prevP.acting.split('\n')[0].replace('表情：', '')}）\n`;
  if (nextP) continuityText += `次のコマ：${nextP.title}（${nextP.acting.split('\n')[0].replace('表情：', '')}）`;
  if (!prevP && nextP) continuityText = `次のコマ：${nextP.title}`;
  if (prevP && !nextP) continuityText = `前のコマ：${prevP.title}\n（本編ラストカット）`;

  const txtContent = `Geminiで画像を生成してください。
漫画の1コマとして、そのまま使える背景込みの完成画像を作ってください。

【人物】
${p.person}

【演技と画角】
${p.acting}

【背景】
${p.background}

【連続性】
${continuityText}

【出力形式・必須】
${p.aspect}。背景込み・透過不要のJPEG／JPG画像として出力する。
台詞、文字、ルビ、吹き出し、効果音、コマ枠、ページ番号は絶対に描かない。余白に文字を書かない。`;

  fs.writeFileSync(path.join(outDir, `${p.id}.txt`), txtContent, 'utf8');

  allPromptsJson.push({
    id: p.id,
    page: p.page,
    title: p.title,
    width: 768,
    height: 1024,
    file: `examples/kanzen_boheki/prompts/${p.id}.txt`,
    prompt: txtContent
  });
}

// 2. _all_prompts.json を保存
fs.writeFileSync(path.join(outDir, '_all_prompts.json'), JSON.stringify(allPromptsJson, null, 2), 'utf8');

// 3. 人間がChatに貼りやすい総合 prompt_sheet.md を保存
let mdContent = `# 『完全防壁』ミートプロキシ用プロンプトシート（全22コマ）

GeminiのChat（Web UI / Advanced）にコピペして画像を生成するためのプロンプト集です。
1コマずつ順番に貼り付けて生成してください。

---

`;

for (const item of allPromptsJson) {
  mdContent += `### 【${item.id}】${item.page} - ${item.title}\n\n`;
  mdContent += '```text\n' + item.prompt + '\n```\n\n---\n\n';
}

fs.writeFileSync(path.join(outDir, 'prompt_sheet.md'), mdContent, 'utf8');

console.log(`Successfully generated ${panels.length} prompt files in ${outDir}`);
