const STAGES = [['raw', '人物生成'], ['line', '線処理'], ['segment', '前景マスク'], ['background', '背景生成']];

export function openComfyStudio({ modal, heading, esc, options, api, notify, getSettings, characters, characterId, onSettings }) {
  const dialog = modal(`${heading('ComfyUI・LoRA')}<div class="comfy-studio">
    <nav class="comfy-tabs" aria-label="ComfyUI管理">
      <button type="button" data-comfy-tab="workflow">ワークフロー</button>
      <button type="button" data-comfy-tab="lora">LoRA</button>
      <button type="button" data-comfy-tab="training">Colab学習</button>
    </nav>
    <div class="comfy-tab-content"></div>
  </div>`);
  const content = dialog.querySelector('.comfy-tab-content');
  const tabs = dialog.querySelectorAll('[data-comfy-tab]');
  const characterOptions = options(characters.map(item => [item.id, item.name]), characterId);
  let presets, workflowTarget = 'raw';

  async function run(button, action, status) {
    button.disabled = true;
    status.textContent = '処理中…';
    status.classList.remove('inline-error');
    try { await action(); }
    catch (error) {
      status.textContent = error.message;
      status.classList.add('inline-error');
    } finally { button.disabled = false; }
  }

  async function save(data, message) {
    onSettings(await api('/api/comfy/workflows', data));
    notify(message);
  }

  async function workflowTab() {
    const mode = getSettings().mode;
    content.innerHTML = `<div class="comfy-mode"><span>制作ビルド <strong>${mode === 'comfy' ? 'ComfyUI' : 'サンプルモード'}</strong></span>
      <button class="small" id="comfy-mode">${mode === 'comfy' ? 'サンプルモードに戻す' : 'ローカル構成でComfyUIを有効にする'}</button></div>
      <p class="help-text">制作ビルドで使う設定です。キャラ別設定があれば、共通の人物生成より優先します。</p>
      <label class="field"><span class="field-title">割り当て先</span><select id="comfy-target">${options([
        ...STAGES, ...characters.map(item => [`character:${item.id}`, `キャラ別 · ${item.name}`]),
      ], workflowTarget)}</select></label>
      <p id="comfy-current" class="help-text"></p>
      <div class="comfy-actions">
        <button class="small" id="comfy-preset-local">Animagine XL の設定</button>
        <button class="small" id="comfy-preset-i2i">Animagine I2I の設定</button>
        <button class="small" id="comfy-preset-klein">FLUX.2 Klein の設定</button>
        <label class="comfy-file field"><span class="field-title">Export (API) JSON を選択</span><input type="file" id="comfy-import" accept=".json,application/json"></label>
      </div>
      <label class="field"><span class="field-title">ワークフロー・入力・出力</span><textarea class="settings-code" id="comfy-spec" spellcheck="false"></textarea></label>
      <p class="help-text">読み込んだグラフのノードIDに合わせて bindings と outputs を確認してください。</p>
      <p id="comfy-workflow-status" class="help-text" role="status"></p>
      <div class="comfy-actions"><button class="primary small" id="comfy-save">割り当てを保存</button><button class="small" id="comfy-inherit" hidden>共通の人物生成に戻す</button></div>`;
    const find = id => content.querySelector(`#comfy-${id}`);
    const selector = find('target'), editor = find('spec'), status = find('workflow-status');
    const target = () => selector.value.startsWith('character:')
      ? { scope: 'characters', key: selector.value.slice('character:'.length) }
      : { scope: 'workflows', key: selector.value };
    const showSpec = () => {
      const { scope, key } = target();
      const settings = getSettings(), spec = settings[scope]?.[key];
      const inherited = scope === 'characters' && !spec ? settings.workflows?.raw : null;
      find('current').textContent = spec
        ? `保存済み · ${typeof spec.workflow === 'string' ? spec.workflow : '埋め込みAPI JSON'}`
        : inherited ? '共通の人物生成を使用中' : 'ワークフロー未設定';
      editor.value = JSON.stringify(spec ?? inherited ?? { workflow: {}, bindings: {}, outputs: { image: '' } }, null, 2);
      find('inherit').hidden = scope !== 'characters' || !spec;
      const sharedStage = scope === 'workflows' && ['line', 'segment'].includes(key);
      find('preset-local').textContent = sharedStage ? '同梱の設定' : 'Animagine XL の設定';
      find('preset-i2i').hidden = sharedStage || (scope === 'workflows' && key !== 'raw');
      find('preset-klein').hidden = sharedStage;
      find('import').value = '';
      status.textContent = '';
      status.classList.remove('inline-error');
    };
    showSpec();
    selector.onchange = () => { workflowTarget = selector.value; showSpec(); };
    find('mode').onclick = event => run(event.currentTarget, async () => {
      await save({ mode: mode === 'comfy' ? 'mock' : 'comfy' }, '制作ビルドのモードを変更しました');
      if (content.contains(editor)) await workflowTab();
    }, status);
    for (const [btnSuffix, presetKey] of [['local', 'local'], ['i2i', 'animagine_i2i'], ['klein', 'klein']]) {
      find(`preset-${btnSuffix}`).onclick = event => run(event.currentTarget, async () => {
        const selected = selector.value;
        presets ??= await api('/api/comfy/workflows');
        if (selector.value !== selected || !content.contains(editor)) return;
        const stage = target().scope === 'characters' ? 'raw' : target().key;
        editor.value = JSON.stringify(presets[presetKey][stage], null, 2);
        status.textContent = 'プリセットを読み込みました。割り当てを保存してください。';
      }, status);
    }
    find('import').onchange = async event => {
      const input = event.currentTarget, file = input.files[0];
      if (!file) return;
      try {
        const selected = selector.value;
        const graph = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
        if (selector.value !== selected) return;
        if (!graph || typeof graph !== 'object' || Array.isArray(graph) || 'nodes' in graph) {
          throw new Error('ComfyUI の「Export (API)」形式の JSON を選んでください');
        }
        editor.value = JSON.stringify({ ...JSON.parse(editor.value), workflow: graph }, null, 2);
        status.classList.remove('inline-error');
        status.textContent = `${file.name} を読み込みました。入力と出力を確認して保存してください。`;
      } catch (error) {
        status.textContent = error.message;
        status.classList.add('inline-error');
      } finally { input.value = ''; }
    };
    find('save').onclick = event => run(event.currentTarget, async () => {
      await save({ ...target(), spec: JSON.parse(editor.value) }, 'ワークフローの割り当てを保存しました');
      if (content.contains(editor)) showSpec();
    }, status);
    find('inherit').onclick = event => run(event.currentTarget, async () => {
      await save({ ...target(), spec: null }, '共通の人物生成に戻しました');
      if (content.contains(editor)) showSpec();
    }, status);
  }

  async function loraTab() {
    let readinessHTML = '<p class="help-text">LoRA準備状態を確認中…</p>';
    try {
      const rd = await api('/api/lora/readiness');
      const badgeStyle = rd.all_ready ? 'background:#1a3a2a;border:1px solid #2e7d32;color:#a5d6a7' : 'background:#3a2a1a;border:1px solid #e65100;color:#ffcc80';
      readinessHTML = `<div style="margin-bottom:12px;padding:8px 12px;border-radius:6px;font-size:12px;${badgeStyle}"><strong>${rd.all_ready?'✨ 全員分のLoRAが準備完了！':'⚠️ LoRA未準備のキャラクターがあります'}</strong><br>${esc(rd.summary)}</div>`;
    } catch (_) {}

    content.innerHTML = `${readinessHTML}<p class="help-text">学習済みの <code>.safetensors</code> を接続先の ComfyUI の <code>models/loras/</code> に置いて、一覧を更新します。使用するワークフローと同じモデル系の LoRA を選んでください。</p>
      <div class="comfy-actions"><button class="small" id="comfy-refresh-loras">一覧を更新</button><span class="help-text">${esc(getSettings().comfy_url)}</span></div>
      <label class="field"><span class="field-title">ComfyUIに登録済みのLoRA</span><select id="comfy-lora" disabled><option value="">一覧を更新してください</option></select></label>
      <div class="comfy-actions"><label class="field"><span class="field-title">キャラクター</span><select id="comfy-lora-character">${characterOptions}</select></label>
        <label class="field"><span class="field-title">モデル強度</span><input id="comfy-lora-strength" type="number" min="0" max="2" step="0.05" value="0.8" required></label></div>
      <p id="comfy-lora-current" class="help-text"></p>
      <p id="comfy-lora-status" class="help-text" role="status"></p>
      <div class="comfy-actions"><button class="primary small" id="comfy-assign-lora" disabled>キャラに割り当てる</button></div>
      <p class="help-text">学習キャプションのトリガーを生成時のポジティブプロンプトに入れてください。</p>`;
    const find = id => content.querySelector(`#comfy-${id}`);
    const status = find('lora-status'), list = find('lora'), assign = find('assign-lora'), character = find('lora-character');
    const showAssigned = () => {
      const settings = getSettings(), spec = settings.characters?.[character.value] ?? settings.workflows?.raw;
      const names = Object.values(spec?.workflow ?? {}).filter(node => ['LoraLoader', 'LoraLoaderModelOnly'].includes(node?.class_type))
        .map(node => node.inputs?.lora_name).filter(Boolean);
      find('lora-current').textContent = names.length ? `現在のワークフローのLoRA · ${names.join(' / ')}` : '';
    };
    showAssigned();
    character.onchange = showAssigned;
    find('refresh-loras').onclick = event => run(event.currentTarget, async () => {
      assign.disabled = true;
      list.disabled = true;
      const { models } = await api('/api/comfy/loras');
      list.innerHTML = models.length ? options(models.map(name => [name, name]), list.value) : '<option value="">利用できるLoRAはありません</option>';
      list.disabled = !models.length;
      assign.disabled = !models.length || !character.value;
      status.textContent = `ComfyUIで認識された .safetensors · ${models.length} 件`;
    }, status);
    assign.onclick = event => {
      const strength = find('lora-strength');
      if (!strength.reportValidity()) return;
      return run(event.currentTarget, async () => {
        await save({ scope: 'characters', key: character.value, lora: list.value, strength: strength.valueAsNumber }, 'キャラ別ワークフローにLoRAを割り当てました');
        if (content.contains(list)) showAssigned();
        status.textContent = '割り当てを保存しました。';
      }, status);
    };
  }

  async function trainingTab() {
    content.innerHTML = `<p class="help-text">Animagine XL 4.0（SDXL）のキャラLoRAを Google Colab の GPU で学習します。キャラシートの画像とキャプションをペアにしたデータセットを使います。</p>
      <label class="field"><span class="field-title">学習セット</span><select id="comfy-dataset" disabled><option>読込中…</option></select></label>
      <div class="comfy-actions">
        <button class="primary small" id="comfy-train-local" disabled>⚡ ローカルでLoRA学習を開始（RTX 5060 Ti）</button>
        <button class="small" id="comfy-dataset-download" disabled>学習ZIPを保存</button>
        <a class="comfy-link" href="/api/lora/notebook" download>ノートブック</a>
        <a class="comfy-link" href="https://colab.research.google.com/" target="_blank" rel="noopener noreferrer">Colab ↗</a>
      </div>
      <p id="comfy-dataset-status" class="help-text" role="status"></p>
      <ol class="comfy-steps">
        <li><strong>ローカル推奨:</strong> 「ローカルでLoRA学習を開始」を押すと、PCのRTX 5060 Tiで約15分で学習が完了し、自動的にComfyUIへ配備されます。</li>
        <li><strong>Colabの場合:</strong> ZIPを保存して Google Drive の <code>MangaGitflow/input/</code> に置き、Colabで実行します。</li>
      </ol>`;
    const list = content.querySelector('#comfy-dataset'), button = content.querySelector('#comfy-dataset-download');
    const localBtn = content.querySelector('#comfy-train-local');
    const status = content.querySelector('#comfy-dataset-status');
    try {
      const datasets = await api('/api/lora/datasets');
      list.innerHTML = datasets.length ? options(datasets.map(id => [id, id]), characterId) : '<option>学習セットがありません</option>';
      list.disabled = !datasets.length;
      button.disabled = !datasets.length;
      if (localBtn) localBtn.disabled = !datasets.length;
      if (!datasets.length) status.textContent = 'build/characters/<ID>/dataset/ に画像と同名の .txt を用意してください。';
    } catch (error) { list.innerHTML = '<option>取得できませんでした</option>'; status.textContent = error.message; status.classList.add('inline-error'); }
    if (localBtn) {
      localBtn.onclick = event => run(event.currentTarget, async () => {
        const id = list.value;
        status.textContent = `[${id}] のローカルLoRA学習を開始しています…（約15分）`;
        const res = await api('/api/lora/train-local', { character: id, steps: 600 });
        status.textContent = `[${id}] のローカルLoRA学習をバックグラウンドで開始しました！完了すると自動的にComfyUIに配備されます。`;
      }, status);
    }
    button.onclick = event => run(event.currentTarget, async () => {
      const id = list.value;
      const response = await fetch(`/api/lora/dataset?id=${encodeURIComponent(id)}`);
      if (!response.ok) throw new Error((await response.json()).error);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement('a');
      link.href = url;
      link.download = `${id}-dataset.zip`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30_000);
      status.textContent = `${link.download} を保存しました。`;
    }, status);
  }

  function open(tab) {
    tabs.forEach(button => button.setAttribute('aria-pressed', String(button.dataset.comfyTab === tab)));
    ({ workflow: workflowTab, lora: loraTab, training: trainingTab })[tab]();
  }
  tabs.forEach(button => { button.onclick = () => open(button.dataset.comfyTab); });
  open('workflow');
}
