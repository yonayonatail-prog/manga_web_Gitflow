import { readdir, lstat, readFile } from 'node:fs/promises';
import { extname, join } from 'node:path';
import { zip } from './zip.mjs';

const DATASET_ID = /^[a-z0-9][a-z0-9_-]{0,99}$/i;
const IMAGE = /\.(png|jpe?g|webp)$/i;
const DATASET_LIMIT = 256 * 1024 * 1024;

export async function listTrainingDatasets(build) {
  const root = join(build, 'characters');
  const entries = await readdir(root, { withFileTypes: true }).catch(error => {
    if (error.code === 'ENOENT') return [];
    throw error;
  });
  const datasets = await Promise.all(entries.filter(entry => entry.isDirectory() && DATASET_ID.test(entry.name)).map(async entry => {
    const dir = await lstat(join(root, entry.name, 'dataset')).catch(error => {
      if (error.code === 'ENOENT') return null;
      throw error;
    });
    return dir?.isDirectory() ? entry.name : null;
  }));
  return datasets.filter(Boolean).sort();
}

export async function trainingZip(build, id) {
  if (!(await listTrainingDatasets(build)).includes(id)) throw new Error('学習セットが見つかりません');
  const dir = join(build, 'characters', id, 'dataset');
  const entries = await readdir(dir, { withFileTypes: true });
  const names = new Set(entries.filter(entry => entry.isFile()).map(entry => entry.name));
  const images = [...names].filter(name => IMAGE.test(name)).sort();
  if (!images.length) throw new Error('学習画像がありません');
  const files = {};
  const stems = new Set();
  let size = 0;
  for (const [index, name] of images.entries()) {
    const suffix = extname(name);
    const stem = name.slice(0, -suffix.length);
    const caption = `${stem}.txt`;
    if (stems.has(stem.toLowerCase())) throw new Error(`同じ名前の学習画像があります (${name})`);
    if (!names.has(caption)) throw new Error(`キャプションがありません (${caption})`);
    stems.add(stem.toLowerCase());
    const imagePath = join(dir, name), captionPath = join(dir, caption);
    size += (await lstat(imagePath)).size + (await lstat(captionPath)).size;
    if (size > DATASET_LIMIT) throw new Error('学習セットは256MB以内にしてください');
    const [image, text] = await Promise.all([readFile(imagePath), readFile(captionPath, 'utf8')]);
    if (!image.length || !text.trim()) throw new Error(`画像またはキャプションが空です (${name})`);
    const key = `dataset/${String(index + 1).padStart(3, '0')}`;
    files[key + suffix.toLowerCase()] = image;
    files[key + '.txt'] = text;
  }
  return zip(files);
}

const STANDARD_LOADERS = new Set(['LoraLoader', 'LoraLoaderModelOnly']);

export function setWorkflowLora(spec, graph, name, strength) {
  if (!Number.isFinite(strength) || strength < 0 || strength > 2) throw new Error('LoRA強度は0〜2で指定してください');
  const workflow = structuredClone(graph);
  const bound = Object.values(spec.bindings).flat();
  const loaders = Object.entries(workflow).filter(([, node]) => STANDARD_LOADERS.has(node.class_type));
  if (loaders.length > 1) throw new Error('LoRAノードが複数あります。ワークフローで使用するノードを指定してください');
  if (loaders.length === 1) {
    const [[id, loader]] = loaders;
    if (['lora_name', 'strength_model'].some(field => bound.includes(`${id}.${field}`))) {
      throw new Error('このLoRAはコマのパラメーターから指定されています。ワークフローで bindings を確認してください');
    }
    loader.inputs.lora_name = name;
    loader.inputs.strength_model = strength;
  } else {
    const sampler = workflow['5'], checkpoint = workflow['1'];
    if (sampler?.class_type !== 'KSampler' || bound.includes('5.model') || sampler.inputs.model?.[0] !== '1' || sampler.inputs.model?.[1] !== 0 ||
        checkpoint?.class_type !== 'CheckpointLoaderSimple' || !/^animagine-xl-4\.0(?:-opt)?\.safetensors$/i.test(checkpoint.inputs.ckpt_name)) {
      throw new Error('LoRAノードの自動追加は同梱のAnimagine XL人物ワークフローに対応しています。カスタムワークフローではLoRAノードを用意してください');
    }
    let id = 8;
    while (Object.hasOwn(workflow, id)) id++;
    workflow[id] = { class_type: 'LoraLoaderModelOnly', inputs: { model: sampler.inputs.model, lora_name: name, strength_model: strength } };
    sampler.inputs.model = [String(id), 0];
  }
  return { ...spec, workflow };
}
