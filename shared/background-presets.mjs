/**
 * Procedural manga background presets, palettes, cutouts, and cross-runtime
 * rendering engine (browser Canvas2D + zero-dependency Node SoftwareCanvas2D).
 */

export const BACKGROUND_CATEGORIES = [
  { id: 'all', label: 'すべて' },
  { id: 'basic', label: '基本' },
  { id: 'brush', label: '不穏ブラシ' },
  { id: 'tone', label: '不穏トーン' },
  { id: 'comic', label: '演出・フラッシュ' }
];

export const BACKGROUND_PALETTES = {
  mono: { label: 'モノクロ', paper: '#fffefa', ink: '#181a1d', mid: '#84878d' },
  warm: { label: 'クリーム', paper: '#fffbe4', ink: '#2b1e2e', mid: '#8e7c85' },
  sepia: { label: 'セピア', paper: '#f7efe0', ink: '#3b2b20', mid: '#8d7865' },
  cool: { label: 'クール青', paper: '#f1f5fb', ink: '#171f2e', mid: '#6f7c92' }
};

export const CUTOUT_MODES = [
  ['none', 'なし'],
  ['flash', 'フラッシュ（集中線窓）'],
  ['radial_flash', '放射フラッシュ抜き'],
  ['soft_vignette', 'やわらか白抜き'],
  ['slash', '斜線カケアミ抜き']
];

export const LEGACY_BASIC_BACKGROUND_TYPES = ['school', 'tone', 'white', 'night', 'gradient'];

const BASE_DEFAULTS = {
  density: 0.65,
  scale: 1.0,
  angle: 0,
  invert: false,
  palette: 'mono',
  center: { x: 0.5, y: 0.5 },
  cutout: 'none',
  cutout_radius: 0.36,
  cutout_scale: 1.0,
  seed: 42
};

export const BACKGROUND_PRESET_META = [
  // Basic (5)
  {
    id: 'white', label: '白', category: 'basic',
    description: '無地の原稿用紙',
    supportsCenter: false, supportsAngle: false, supportsSeed: false,
    defaults: { density: 0.0 }
  },
  {
    id: 'tone', label: 'スクリーントーン', category: 'basic',
    description: '均一な基本網点トーン',
    supportsCenter: false, supportsAngle: true, supportsSeed: false,
    defaults: { density: 0.35, scale: 1.0, angle: 45 }
  },
  {
    id: 'gradient', label: '淡いグラデーション', category: 'basic',
    description: '柔らかい斜めグラデーション',
    supportsCenter: false, supportsAngle: true, supportsSeed: false,
    defaults: { density: 0.25, angle: 160 }
  },
  {
    id: 'night', label: '夜', category: 'basic',
    description: '夜の暗いグラデーション',
    supportsCenter: false, supportsAngle: true, supportsSeed: false,
    defaults: { density: 0.85, angle: 180 }
  },
  {
    id: 'school', label: '放課後の教室', category: 'basic',
    description: '斜めの窓枠と教室のライン',
    supportsCenter: false, supportsAngle: false, supportsSeed: false,
    defaults: { density: 0.45 }
  },

  // Uneasy Brush (10)
  {
    id: 'erase_radial', label: '消し用・放射状線', category: 'brush',
    description: 'ベタを放射状の白線で削るフラッシュ',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.72, scale: 1.0, center: { x: 0.78, y: 0.72 }, seed: 101 }
  },
  {
    id: 'erase_slash', label: '消し用・斜線', category: 'brush',
    description: 'ベタを斜線カケアミ風に削り抜く',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.68, scale: 1.0, angle: -28, center: { x: 0.5, y: 0.5 }, seed: 102 }
  },
  {
    id: 'erase_hatch_35', label: '消し用・35mmカケアミ', category: 'brush',
    description: '細密な多方向カケアミで削り抜く',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.68, scale: 1.0, angle: 15, center: { x: 0.68, y: 0.62 }, seed: 103 }
  },
  {
    id: 'dot_mist', label: 'ドット網モヤ', category: 'brush',
    description: '点描ドット網と有機的モヤの混合',
    supportsCenter: false, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.7, scale: 1.0, angle: 45, seed: 104 }
  },
  {
    id: 'zozo_drip', label: 'ぞぞぞ背景上', category: 'brush',
    description: '上から垂れ下がる戦慄の縦かすれ線',
    supportsCenter: false, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.72, scale: 1.0, seed: 105 }
  },
  {
    id: 'suspicious_lines', label: 'あやしい線２', category: 'brush',
    description: '白い光筋と上下に広がる点描砂目',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.62, scale: 1.0, angle: -8, center: { x: 0.5, y: 0.45 }, seed: 106 }
  },
  {
    id: 'gloomy_drip', label: 'どんより３', category: 'brush',
    description: '不揃いに垂れる太い落ち込み縦線',
    supportsCenter: false, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.65, scale: 1.0, seed: 107 }
  },
  {
    id: 'cloud_gauze', label: '雲ガーゼ', category: 'brush',
    description: '中央を白く抜く濃い粒子モヤの囲み',
    supportsCenter: true, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.78, scale: 1.0, center: { x: 0.5, y: 0.48 }, seed: 108 }
  },
  {
    id: 'menace_hatch', label: '凄みハッチ', category: 'brush',
    description: '荒々しい斜線ハッチングの塊を散らす',
    supportsCenter: false, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.55, scale: 1.0, angle: 35, seed: 109 }
  },
  {
    id: 'eerie_lines', label: '不気味線改', category: 'brush',
    description: '周囲からうねり迫る不気味な細線束',
    supportsCenter: true, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.7, scale: 1.0, center: { x: 0.5, y: 0.48 }, seed: 110 }
  },

  // Uneasy Tone (8)
  {
    id: 'uneasy_mist', label: '不穏_PB0004', category: 'tone',
    description: '黒い霧モヤと荒い斑点の不穏背景',
    supportsCenter: false, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.72, scale: 1.0, seed: 201 }
  },
  {
    id: 'noise_splatter', label: 'ノイズ01_CS', category: 'tone',
    description: '黒地に激しい白飛沫と縦ノイズ',
    supportsCenter: false, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.75, scale: 1.0, seed: 202 }
  },
  {
    id: 'mottled_grad', label: 'まだらグラデ', category: 'tone',
    description: '雲状のまだら模様で抜ける黒グラデ',
    supportsCenter: false, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.72, scale: 1.0, angle: 0, seed: 203 }
  },
  {
    id: 'watercolor_hatch_mist', label: '水彩カケもや', category: 'tone',
    description: '淡い水彩の滲みと細かな点描モヤ',
    supportsCenter: false, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.45, scale: 1.0, angle: 45, seed: 204 }
  },
  {
    id: 'marble_swirl', label: 'マーブル模様２', category: 'tone',
    description: 'グレーがうねり混ざるマーブル渦巻き',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.48, scale: 1.0, angle: 0, center: { x: 0.5, y: 0.5 }, seed: 205 }
  },
  {
    id: 'black_snow', label: '降雪もどき黒', category: 'tone',
    description: '下から立ち込める不穏な黒粒グラデ',
    supportsCenter: false, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.72, scale: 1.0, seed: 206 }
  },
  {
    id: 'lightning_flash', label: 'イナズマフラッシュ', category: 'tone',
    description: '黒ベタに走る稲妻と白い閃光爆発',
    supportsCenter: true, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.8, scale: 1.0, center: { x: 0.48, y: 0.36 }, seed: 207 }
  },
  {
    id: 'kira_hatch', label: 'キラふわカケアミ01b', category: 'tone',
    description: '淡いカケアミと柔らかい発光モヤ',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.35, scale: 1.0, angle: 45, center: { x: 0.5, y: 0.35 }, seed: 208 }
  },

  // Comic / Flash (2)
  {
    id: 'halftone_flash', label: 'ドット網＋フラッシュ', category: 'comic',
    description: '全面ドット網点に白抜き集中線窓を配置',
    supportsCenter: true, supportsAngle: true, supportsSeed: true,
    defaults: { density: 0.62, scale: 1.0, angle: 45, center: { x: 0.28, y: 0.5 }, cutout_radius: 0.38, cutout_scale: 1.0, seed: 301 }
  },
  {
    id: 'flash_only', label: 'フラッシュのみ', category: 'comic',
    description: 'ドット網なしの白抜き集中線フラッシュ',
    supportsCenter: true, supportsAngle: false, supportsSeed: true,
    defaults: { density: 0.62, scale: 1.0, center: { x: 0.28, y: 0.5 }, cutout_radius: 0.38, cutout_scale: 1.0, seed: 301 }
  }
];

export const PRESET_BACKGROUND_TYPES = BACKGROUND_PRESET_META.map(m => m.id);
export const ALL_BACKGROUND_TYPES = [...PRESET_BACKGROUND_TYPES, 'image', 'scene3d'];

const META_BY_ID = new Map(BACKGROUND_PRESET_META.map(m => [m.id, m]));

export function getBackgroundPresetMeta(type) {
  return META_BY_ID.get(type) ?? null;
}

export function isPresetBackgroundType(type) {
  return META_BY_ID.has(type);
}

const clamp = (v, min, max) => Math.max(min, Math.min(max, v));

export function resolveBackgroundOptions(type, raw = {}) {
  const meta = getBackgroundPresetMeta(type);
  const d = meta?.defaults ?? {};
  const src = raw && typeof raw === 'object' ? raw : {};
  const rawCenter = src.center && typeof src.center === 'object' ? src.center : null;
  const defCenter = d.center ?? BASE_DEFAULTS.center;
  const palette = BACKGROUND_PALETTES[src.palette] ? src.palette : (d.palette ?? BASE_DEFAULTS.palette);
  const cutout = ['none', 'flash', 'radial_flash', 'soft_vignette', 'slash'].includes(src.cutout) ? src.cutout : 'none';
  return {
    density: clamp(Number.isFinite(Number(src.density)) ? Number(src.density) : (d.density ?? BASE_DEFAULTS.density), 0, 1),
    scale: clamp(Number.isFinite(Number(src.scale)) ? Number(src.scale) : (d.scale ?? BASE_DEFAULTS.scale), 0.25, 4),
    angle: clamp(Number.isFinite(Number(src.angle)) ? Number(src.angle) : (d.angle ?? BASE_DEFAULTS.angle), -180, 180),
    invert: typeof src.invert === 'boolean' ? src.invert : Boolean(d.invert ?? false),
    palette,
    center: {
      x: clamp(Number.isFinite(Number(rawCenter?.x)) ? Number(rawCenter.x) : defCenter.x, -0.5, 1.5),
      y: clamp(Number.isFinite(Number(rawCenter?.y)) ? Number(rawCenter.y) : defCenter.y, -0.5, 1.5)
    },
    cutout,
    cutout_radius: clamp(Number.isFinite(Number(src.cutout_radius)) ? Number(src.cutout_radius) : (d.cutout_radius ?? BASE_DEFAULTS.cutout_radius), 0.05, 1.0),
    cutout_scale: clamp(Number.isFinite(Number(src.cutout_scale)) ? Number(src.cutout_scale) : (d.cutout_scale ?? BASE_DEFAULTS.cutout_scale), 0.25, 4),
    seed: clamp(Number.isInteger(Number(src.seed)) ? Number(src.seed) : (d.seed ?? BASE_DEFAULTS.seed), 0, 999999)
  };
}

export function presetUsesCenterHandle(type, rawOptions) {
  const meta = getBackgroundPresetMeta(type);
  if (meta?.supportsCenter) return true;
  return Boolean(rawOptions?.cutout && rawOptions.cutout !== 'none');
}

export function hasCustomBackgroundOptions(background) {
  if (!background || typeof background !== 'object') return false;
  const opts = background.options;
  if (opts && typeof opts === 'object' && Object.keys(opts).length > 0) return true;
  const tr = background.transform;
  if (tr && (tr.flip || Math.abs(tr.x ?? 0) > 1e-4 || Math.abs(tr.y ?? 0) > 1e-4 || Math.abs((tr.scale ?? 1) - 1) > 1e-4)) {
    return true;
  }
  return false;
}

// ============================================================================
// Deterministic PRNG, Color & Noise Primitives
// ============================================================================

function mulberry32(seed) {
  let a = (seed >>> 0) + 0x6d2b79f5;
  return function () {
    a = Math.imul(a ^ (a >>> 15), a | 1);
    a ^= a + Math.imul(a ^ (a >>> 7), a | 61);
    return ((a ^ (a >>> 14)) >>> 0) / 4294967296;
  };
}

function hashInt2(ix, iy, seed) {
  let h = (Math.imul(ix, 374761393) + Math.imul(iy, 668265263) + Math.imul(seed | 0, 1442695041)) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

function valueNoise2D(x, y, seed) {
  const ix = Math.floor(x);
  const iy = Math.floor(y);
  const fx = x - ix;
  const fy = y - iy;
  const ux = fx * fx * (3 - 2 * fx);
  const uy = fy * fy * (3 - 2 * fy);
  const a = hashInt2(ix, iy, seed);
  const b = hashInt2(ix + 1, iy, seed);
  const c = hashInt2(ix, iy + 1, seed);
  const d = hashInt2(ix + 1, iy + 1, seed);
  return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy;
}

function fbm2D(x, y, seed, octaves = 4) {
  let val = 0;
  let amp = 0.5;
  let freq = 1.0;
  let norm = 0;
  for (let i = 0; i < octaves; i++) {
    val += amp * valueNoise2D(x * freq, y * freq, seed + i * 97);
    norm += amp;
    amp *= 0.5;
    freq *= 2.03;
  }
  return val / norm;
}

function valueNoise1D(x, seed) {
  const ix = Math.floor(x);
  const fx = x - ix;
  const ux = fx * fx * (3 - 2 * fx);
  const a = hashInt2(ix, 17, seed);
  const b = hashInt2(ix + 1, 17, seed);
  return a + (b - a) * ux;
}

function fbm1D(x, seed, octaves = 4) {
  let val = 0;
  let amp = 0.5;
  let freq = 1;
  let norm = 0;
  for (let i = 0; i < octaves; i++) {
    val += amp * valueNoise1D(x * freq, seed + i * 53);
    norm += amp;
    amp *= 0.5;
    freq *= 2.07;
  }
  return val / norm;
}

function hexToRgb(hex) {
  const clean = String(hex || '#000000').replace('#', '');
  const n = parseInt(clean.length === 3 ? clean.replace(/(.)/g, '$1$1') : clean, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function rgbStr(rgb, alpha = 1) {
  if (alpha >= 0.999) return `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
  return `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${clamp(alpha, 0, 1).toFixed(4)})`;
}

function resolveColors(opts) {
  const pal = BACKGROUND_PALETTES[opts.palette] ?? BACKGROUND_PALETTES.mono;
  const paper = hexToRgb(pal.paper);
  const ink = hexToRgb(pal.ink);
  return opts.invert ? { paper: ink, ink: paper } : { paper, ink };
}

function smoothstep(edge0, edge1, x) {
  const span = edge1 - edge0;
  const denom = Math.abs(span) < 1e-6 ? (span < 0 ? -1e-6 : 1e-6) : span;
  const t = clamp((x - edge0) / denom, 0, 1);
  return t * t * (3 - 2 * t);
}

// ============================================================================
// Lightweight Zero-Dependency Software 2D Context (for Node PNG generation)
// ============================================================================

function parseCssColor(str) {
  if (typeof str !== 'string') return [0, 0, 0, 255];
  if (str.startsWith('#')) {
    const [r, g, b] = hexToRgb(str);
    return [r, g, b, 255];
  }
  const m = str.match(/rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)/i);
  if (m) {
    return [
      clamp(Math.round(Number(m[1])), 0, 255),
      clamp(Math.round(Number(m[2])), 0, 255),
      clamp(Math.round(Number(m[3])), 0, 255),
      m[4] !== undefined ? clamp(Math.round(Number(m[4]) * 255), 0, 255) : 255
    ];
  }
  return [0, 0, 0, 255];
}

class SoftwareGradient {
  constructor(kind, params) {
    this.kind = kind;
    this.params = params;
    this.stops = [];
  }
  addColorStop(offset, color) {
    this.stops.push({ offset: clamp(offset, 0, 1), rgba: parseCssColor(color) });
    this.stops.sort((a, b) => a.offset - b.offset);
  }
  sample(x, y) {
    if (!this.stops.length) return [0, 0, 0, 0];
    let t = 0;
    if (this.kind === 'linear') {
      const [x0, y0, x1, y1] = this.params;
      const dx = x1 - x0;
      const dy = y1 - y0;
      const len2 = dx * dx + dy * dy;
      t = len2 > 1e-6 ? ((x - x0) * dx + (y - y0) * dy) / len2 : 0;
    } else {
      const [x0, y0, r0, x1, y1, r1] = this.params;
      const dx = x - x1;
      const dy = y - y1;
      const dist = Math.hypot(dx, dy);
      const span = Math.max(1e-6, r1 - r0);
      t = (dist - r0) / span;
    }
    t = clamp(t, 0, 1);
    if (t <= this.stops[0].offset) return this.stops[0].rgba;
    for (let i = 1; i < this.stops.length; i++) {
      const a = this.stops[i - 1];
      const b = this.stops[i];
      if (t <= b.offset) {
        const u = (t - a.offset) / Math.max(1e-6, b.offset - a.offset);
        return [
          Math.round(a.rgba[0] + (b.rgba[0] - a.rgba[0]) * u),
          Math.round(a.rgba[1] + (b.rgba[1] - a.rgba[1]) * u),
          Math.round(a.rgba[2] + (b.rgba[2] - a.rgba[2]) * u),
          Math.round(a.rgba[3] + (b.rgba[3] - a.rgba[3]) * u)
        ];
      }
    }
    return this.stops[this.stops.length - 1].rgba;
  }
}

export function createSoftwareCanvas(width, height) {
  const W = Math.max(1, Math.round(width));
  const H = Math.max(1, Math.round(height));
  const data = new Uint8ClampedArray(W * H * 4);
  for (let i = 3; i < data.length; i += 4) data[i] = 255;

  const stateStack = [];
  let state = {
    matrix: [1, 0, 0, 1, 0, 0],
    fillStyle: '#000000',
    strokeStyle: '#000000',
    lineWidth: 1,
    globalAlpha: 1,
    lineCap: 'butt',
    lineJoin: 'miter',
    clipRect: { x0: 0, y0: 0, x1: W, y1: H }
  };

  let subpaths = [];
  let curPath = null;
  let curPt = [0, 0];

  const transformPt = (x, y) => {
    const m = state.matrix;
    return [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
  };

  const avgScale = () => {
    const m = state.matrix;
    return (Math.hypot(m[0], m[1]) + Math.hypot(m[2], m[3])) * 0.5;
  };

  const blendPixel = (x, y, r, g, b, aByte) => {
    if (x < state.clipRect.x0 || x >= state.clipRect.x1 || y < state.clipRect.y0 || y >= state.clipRect.y1) return;
    if (x < 0 || x >= W || y < 0 || y >= H) return;
    const alpha = (aByte / 255) * state.globalAlpha;
    if (alpha <= 0.002) return;
    const idx = (y * W + x) * 4;
    if (alpha >= 0.996) {
      data[idx] = r;
      data[idx + 1] = g;
      data[idx + 2] = b;
      data[idx + 3] = 255;
      return;
    }
    const inv = 1 - alpha;
    data[idx] = Math.round(data[idx] * inv + r * alpha);
    data[idx + 1] = Math.round(data[idx + 1] * inv + g * alpha);
    data[idx + 2] = Math.round(data[idx + 2] * inv + b * alpha);
    data[idx + 3] = 255;
  };

  const sampleStyle = (style, x, y) => {
    if (style instanceof SoftwareGradient) {
      // Map screen coords back through inverse matrix if needed; gradients in our renderer are defined in local coords
      const m = state.matrix;
      const det = m[0] * m[3] - m[1] * m[2];
      if (Math.abs(det) > 1e-6) {
        const lx = ((x - m[4]) * m[3] - (y - m[5]) * m[2]) / det;
        const ly = (m[0] * (y - m[5]) - m[1] * (x - m[4])) / det;
        return style.sample(lx, ly);
      }
      return style.sample(x, y);
    }
    return parseCssColor(style);
  };

  const drawSegment = (x0, y0, x1, y1, radius, style) => {
    const rPad = Math.ceil(radius + 1.5);
    const minX = Math.max(state.clipRect.x0, Math.floor(Math.min(x0, x1) - rPad));
    const maxX = Math.min(state.clipRect.x1 - 1, Math.ceil(Math.max(x0, x1) + rPad));
    const minY = Math.max(state.clipRect.y0, Math.floor(Math.min(y0, y1) - rPad));
    const maxY = Math.min(state.clipRect.y1 - 1, Math.ceil(Math.max(y0, y1) + rPad));
    const dx = x1 - x0;
    const dy = y1 - y0;
    const len2 = dx * dx + dy * dy;
    const isSolid = !(style instanceof SoftwareGradient);
    const solid = isSolid ? parseCssColor(style) : null;

    for (let py = minY; py <= maxY; py++) {
      for (let px = minX; px <= maxX; px++) {
        const t = len2 > 1e-6 ? clamp(((px + 0.5 - x0) * dx + (py + 0.5 - y0) * dy) / len2, 0, 1) : 0;
        const cx = x0 + dx * t;
        const cy = y0 + dy * t;
        const dist = Math.hypot(px + 0.5 - cx, py + 0.5 - cy);
        const cov = clamp(radius + 0.5 - dist, 0, 1);
        if (cov > 0.01) {
          const c = isSolid ? solid : sampleStyle(style, px + 0.5, py + 0.5);
          blendPixel(px, py, c[0], c[1], c[2], Math.round(c[3] * cov));
        }
      }
    }
  };

  const ctx = {
    get width() { return W; },
    get height() { return H; },
    get fillStyle() { return state.fillStyle; },
    set fillStyle(v) { state.fillStyle = v; },
    get strokeStyle() { return state.strokeStyle; },
    set strokeStyle(v) { state.strokeStyle = v; },
    get lineWidth() { return state.lineWidth; },
    set lineWidth(v) { state.lineWidth = Number(v) || 1; },
    get globalAlpha() { return state.globalAlpha; },
    set globalAlpha(v) { state.globalAlpha = clamp(Number(v) ?? 1, 0, 1); },
    get lineCap() { return state.lineCap; },
    set lineCap(v) { state.lineCap = v; },
    get lineJoin() { return state.lineJoin; },
    set lineJoin(v) { state.lineJoin = v; },

    save() {
      stateStack.push({
        matrix: [...state.matrix],
        fillStyle: state.fillStyle,
        strokeStyle: state.strokeStyle,
        lineWidth: state.lineWidth,
        globalAlpha: state.globalAlpha,
        lineCap: state.lineCap,
        lineJoin: state.lineJoin,
        clipRect: { ...state.clipRect }
      });
    },
    restore() {
      if (stateStack.length) state = stateStack.pop();
    },
    translate(tx, ty) {
      const m = state.matrix;
      m[4] += m[0] * tx + m[2] * ty;
      m[5] += m[1] * tx + m[3] * ty;
    },
    rotate(rad) {
      const c = Math.cos(rad), s = Math.sin(rad);
      const [a, b, c0, d, e, f] = state.matrix;
      state.matrix = [a * c + c0 * s, b * c + d * s, a * -s + c0 * c, b * -s + d * c, e, f];
    },
    scale(sx, sy) {
      const m = state.matrix;
      m[0] *= sx; m[1] *= sx;
      m[2] *= sy; m[3] *= sy;
    },
    createLinearGradient(x0, y0, x1, y1) {
      return new SoftwareGradient('linear', [x0, y0, x1, y1]);
    },
    createRadialGradient(x0, y0, r0, x1, y1, r1) {
      return new SoftwareGradient('radial', [x0, y0, r0, x1, y1, r1]);
    },
    createImageData(w, h) {
      return { width: w, height: h, data: new Uint8ClampedArray(w * h * 4) };
    },
    putImageData(imgData, dx, dy) {
      const iw = imgData.width, ih = imgData.height, src = imgData.data;
      const ox = Math.round(dx), oy = Math.round(dy);
      for (let y = 0; y < ih; y++) {
        const ty = oy + y;
        if (ty < 0 || ty >= H) continue;
        for (let x = 0; x < iw; x++) {
          const tx = ox + x;
          if (tx < 0 || tx >= W) continue;
          const si = (y * iw + x) * 4;
          const di = (ty * W + tx) * 4;
          data[di] = src[si];
          data[di + 1] = src[si + 1];
          data[di + 2] = src[si + 2];
          data[di + 3] = src[si + 3];
        }
      }
    },
    fillRect(x, y, w, h) {
      const p0 = transformPt(x, y);
      const p1 = transformPt(x + w, y);
      const p2 = transformPt(x + w, y + h);
      const p3 = transformPt(x, y + h);
      const saved = subpaths;
      subpaths = [{ closed: true, pts: [p0, p1, p2, p3] }];
      ctx.fill();
      subpaths = saved;
    },
    clearRect(x, y, w, h) {
      const p0 = transformPt(x, y);
      const p2 = transformPt(x + w, y + h);
      const x0 = Math.max(0, Math.floor(Math.min(p0[0], p2[0])));
      const x1 = Math.min(W, Math.ceil(Math.max(p0[0], p2[0])));
      const y0 = Math.max(0, Math.floor(Math.min(p0[1], p2[1])));
      const y1 = Math.min(H, Math.ceil(Math.max(p0[1], p2[1])));
      for (let py = y0; py < y1; py++) {
        for (let px = x0; px < x1; px++) {
          const idx = (py * W + px) * 4;
          data[idx] = 0; data[idx + 1] = 0; data[idx + 2] = 0; data[idx + 3] = 0;
        }
      }
    },
    beginPath() {
      subpaths = [];
      curPath = null;
    },
    closePath() {
      if (curPath && curPath.pts.length > 0) {
        curPath.closed = true;
        curPt = [...curPath.pts[0]];
      }
    },
    moveTo(x, y) {
      const p = transformPt(x, y);
      curPath = { closed: false, pts: [p] };
      subpaths.push(curPath);
      curPt = p;
    },
    lineTo(x, y) {
      const p = transformPt(x, y);
      if (!curPath) {
        curPath = { closed: false, pts: [p] };
        subpaths.push(curPath);
      } else {
        curPath.pts.push(p);
      }
      curPt = p;
    },
    quadraticCurveTo(cpx, cpy, x, y) {
      const cp = transformPt(cpx, cpy);
      const end = transformPt(x, y);
      const start = curPt;
      const steps = 12;
      for (let i = 1; i <= steps; i++) {
        const t = i / steps, mt = 1 - t;
        const px = mt * mt * start[0] + 2 * mt * t * cp[0] + t * t * end[0];
        const py = mt * mt * start[1] + 2 * mt * t * cp[1] + t * t * end[1];
        if (!curPath) { curPath = { closed: false, pts: [[px, py]] }; subpaths.push(curPath); }
        else curPath.pts.push([px, py]);
      }
      curPt = end;
    },
    bezierCurveTo(cp1x, cp1y, cp2x, cp2y, x, y) {
      const c1 = transformPt(cp1x, cp1y);
      const c2 = transformPt(cp2x, cp2y);
      const end = transformPt(x, y);
      const start = curPt;
      const steps = 16;
      for (let i = 1; i <= steps; i++) {
        const t = i / steps, mt = 1 - t;
        const px = mt * mt * mt * start[0] + 3 * mt * mt * t * c1[0] + 3 * mt * t * t * c2[0] + t * t * t * end[0];
        const py = mt * mt * mt * start[1] + 3 * mt * mt * t * c1[1] + 3 * mt * t * t * c2[1] + t * t * t * end[1];
        if (!curPath) { curPath = { closed: false, pts: [[px, py]] }; subpaths.push(curPath); }
        else curPath.pts.push([px, py]);
      }
      curPt = end;
    },
    rect(x, y, w, h) {
      ctx.moveTo(x, y);
      ctx.lineTo(x + w, y);
      ctx.lineTo(x + w, y + h);
      ctx.lineTo(x, y + h);
      ctx.closePath();
    },
    arc(cx, cy, r, startAngle, endAngle, ccw = false) {
      let span = endAngle - startAngle;
      if (!ccw && span <= 0) span += Math.PI * 2;
      if (ccw && span >= 0) span -= Math.PI * 2;
      if (Math.abs(span) > Math.PI * 2) span = ccw ? -Math.PI * 2 : Math.PI * 2;
      const steps = Math.max(10, Math.min(48, Math.ceil(Math.abs(span) * Math.max(6, r * avgScale() * 0.4))));
      for (let i = 0; i <= steps; i++) {
        const a = startAngle + (span * i) / steps;
        const px = cx + Math.cos(a) * r;
        const py = cy + Math.sin(a) * r;
        if (i === 0) {
          if (!curPath) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        } else {
          ctx.lineTo(px, py);
        }
      }
    },
    clip() {
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (const sp of subpaths) {
        for (const [x, y] of sp.pts) {
          if (x < minX) minX = x;
          if (y < minY) minY = y;
          if (x > maxX) maxX = x;
          if (y > maxY) maxY = y;
        }
      }
      if (Number.isFinite(minX)) {
        state.clipRect = {
          x0: Math.max(state.clipRect.x0, Math.floor(minX)),
          y0: Math.max(state.clipRect.y0, Math.floor(minY)),
          x1: Math.min(state.clipRect.x1, Math.ceil(maxX)),
          y1: Math.min(state.clipRect.y1, Math.ceil(maxY))
        };
      }
    },
    fill() {
      if (!subpaths.length) return;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      const polys = [];
      for (const sp of subpaths) {
        if (sp.pts.length < 3) continue;
        polys.push(sp.pts);
        for (const [x, y] of sp.pts) {
          if (x < minX) minX = x;
          if (y < minY) minY = y;
          if (x > maxX) maxX = x;
          if (y > maxY) maxY = y;
        }
      }
      if (!polys.length) return;
      const x0 = Math.max(state.clipRect.x0, Math.floor(minX));
      const x1 = Math.min(state.clipRect.x1 - 1, Math.ceil(maxX));
      const y0 = Math.max(state.clipRect.y0, Math.floor(minY));
      const y1 = Math.min(state.clipRect.y1 - 1, Math.ceil(maxY));
      if (x1 < x0 || y1 < y0) return;

      const isSolid = !(state.fillStyle instanceof SoftwareGradient);
      const solid = isSolid ? parseCssColor(state.fillStyle) : null;

      // Fast path for single axis-aligned rectangle
      if (polys.length === 1 && polys[0].length === 4) {
        const p = polys[0];
        const isRect = (Math.abs(p[0][1] - p[1][1]) < 1e-4 && Math.abs(p[2][1] - p[3][1]) < 1e-4 &&
                        Math.abs(p[0][0] - p[3][0]) < 1e-4 && Math.abs(p[1][0] - p[2][0]) < 1e-4);
        if (isRect) {
          for (let py = y0; py <= y1; py++) {
            for (let px = x0; px <= x1; px++) {
              const c = isSolid ? solid : sampleStyle(state.fillStyle, px + 0.5, py + 0.5);
              blendPixel(px, py, c[0], c[1], c[2], c[3]);
            }
          }
          return;
        }
      }

      // Scanline fill with even-odd rule
      for (let py = y0; py <= y1; py++) {
        const sy = py + 0.5;
        const nodes = [];
        for (const pts of polys) {
          for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) {
            const yi = pts[i][1], yj = pts[j][1];
            if ((yi <= sy && yj > sy) || (yj <= sy && yi > sy)) {
              nodes.push(pts[i][0] + ((sy - yi) / (yj - yi)) * (pts[j][0] - pts[i][0]));
            }
          }
        }
        nodes.sort((a, b) => a - b);
        for (let i = 0; i < nodes.length - 1; i += 2) {
          const sx0 = Math.max(x0, Math.floor(nodes[i] + 0.5));
          const sx1 = Math.min(x1, Math.floor(nodes[i + 1] - 0.5));
          for (let px = sx0; px <= sx1; px++) {
            const c = isSolid ? solid : sampleStyle(state.fillStyle, px + 0.5, sy);
            blendPixel(px, py, c[0], c[1], c[2], c[3]);
          }
        }
      }
    },
    stroke() {
      const radius = Math.max(0.25, (state.lineWidth * avgScale()) * 0.5);
      for (const sp of subpaths) {
        const pts = sp.pts;
        if (pts.length < 2) continue;
        for (let i = 1; i < pts.length; i++) {
          drawSegment(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1], radius, state.strokeStyle);
        }
        if (sp.closed && pts.length > 2) {
          const last = pts[pts.length - 1];
          drawSegment(last[0], last[1], pts[0][0], pts[0][1], radius, state.strokeStyle);
        }
      }
    }
  };

  return {
    width: W,
    height: H,
    pixels: data,
    getContext: () => ctx
  };
}

// ============================================================================
// Pixel-Field Evaluators (Shared by Browser ImageData & SoftwareCanvas2D)
// ============================================================================

function renderPixelField(ctx, w, h, opts, sampler) {
  const pw = Math.max(1, Math.round(w));
  const ph = Math.max(1, Math.round(h));
  const imgData = ctx.createImageData(pw, ph);
  const buf = imgData.data;
  const { paper, ink } = resolveColors(opts);
  const pr = paper[0], pg = paper[1], pb = paper[2];
  const dr = ink[0] - pr, dg = ink[1] - pg, db = ink[2] - pb;

  for (let y = 0; y < ph; y++) {
    const ny = (y + 0.5) / ph;
    const rowOff = y * pw * 4;
    for (let x = 0; x < pw; x++) {
      const nx = (x + 0.5) / pw;
      const d = clamp(sampler(x, y, nx, ny), 0, 1);
      const i = rowOff + x * 4;
      buf[i] = Math.round(pr + dr * d);
      buf[i + 1] = Math.round(pg + dg * d);
      buf[i + 2] = Math.round(pb + db * d);
      buf[i + 3] = 255;
    }
  }
  ctx.putImageData(imgData, 0, 0);
}

function drawHalftoneDotsField(ctx, w, h, opts) {
  const pitch = Math.max(3, 6.2 / opts.scale);
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const dotR = pitch * Math.sqrt(clamp(opts.density, 0.02, 0.98) * 0.58);
  renderPixelField(ctx, w, h, opts, (x, y) => {
    const u = x * cosA + y * sinA;
    const v = -x * sinA + y * cosA;
    const gu = ((u / pitch) % 1 + 1) % 1 - 0.5;
    const gv = ((v / pitch) % 1 + 1) % 1 - 0.5;
    const dist = Math.hypot(gu, gv) * pitch;
    return smoothstep(dotR + 0.7, dotR - 0.7, dist);
  });
}

function drawDotMist(ctx, w, h, opts) {
  const pitch = Math.max(2.8, Math.min(w, h) * 0.022 / opts.scale);
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const baseFreq = 3.0 * opts.scale;
  const bias = (opts.density - 0.5) * 0.45;
  const seed = opts.seed;
  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const aspect = w / Math.max(1, h);
    const f1 = fbm2D(nx * baseFreq * aspect, ny * baseFreq, seed, 4);
    const f2 = fbm2D(nx * baseFreq * aspect * 2.2 + 7.1, ny * baseFreq * 2.2 - 3.4, seed + 19, 3);
    const mist = clamp(f1 * 0.68 + f2 * 0.32 + bias, 0, 1);

    // Rotated halftone grid modulated by mist
    const u = x * cosA + y * sinA;
    const v = -x * sinA + y * cosA;
    const gu = ((u / pitch) % 1 + 1) % 1 - 0.5;
    const gv = ((v / pitch) % 1 + 1) % 1 - 0.5;
    const cellDist = Math.hypot(gu, gv) * pitch;
    const dotRadius = pitch * 0.78 * smoothstep(0.16, 0.88, mist);
    const dotVal = smoothstep(dotRadius + 0.65, dotRadius - 0.65, cellDist);

    // Organic stipple scatter around midtones
    const grain = hashInt2(x, y, seed + 41);
    const stipple = grain < mist * 0.65 ? 1 : 0;
    const solid = smoothstep(0.72, 0.92, mist);
    return Math.max(solid, dotVal * 0.88 + stipple * 0.32);
  });
}

function drawZozoDrip(ctx, w, h, opts) {
  const seed = opts.seed;
  const streakScale = 52 * opts.scale;
  const densityBias = (opts.density - 0.5) * 0.5;
  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const colNoise1 = fbm1D(nx * streakScale, seed, 4);
    const colNoise2 = fbm1D(nx * streakScale * 2.7 + 11.3, seed + 23, 3);
    const fineStreak = hashInt2(Math.floor(x / Math.max(1, 1.4 / opts.scale)), 3, seed + 59);
    const strand = colNoise1 * 0.55 + colNoise2 * 0.3 + fineStreak * 0.15;

    // Top-down vertical decay with jagged vertical stretch
    const reach = 0.22 + strand * 0.78 + densityBias * 0.35;
    const yMask = smoothstep(reach + 0.18, Math.max(0.02, reach - 0.24), ny);
    const topSolid = smoothstep(0.24 + densityBias * 0.12, 0.0, ny);
    const verticalBreak = valueNoise2D(nx * streakScale * 1.4, ny * 18 * opts.scale, seed + 83);
    const grain = hashInt2(x, y, seed + 109);

    const baseGrad = smoothstep(0.95, 0.0, ny) * 0.32 * opts.density;
    const lines = yMask * smoothstep(0.32, 0.74, strand * 0.72 + verticalBreak * 0.38);
    const d = Math.max(topSolid * 0.95, lines, baseGrad);
    return d > 0.18 ? (grain < d * 1.15 ? clamp(d * 1.1, 0, 1) : d * 0.45) : d;
  });
}

function drawSuspiciousLines(ctx, w, h, opts) {
  const seed = opts.seed;
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const maxSpan = Math.max(w, h) * 0.65;
  const slitHalf = Math.max(3, Math.min(w, h) * 0.026 / Math.sqrt(opts.scale));
  const dens = opts.density;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const dx = x - cx;
    const dy = y - cy;
    // Slight organic wave on the gap boundary
    const along = dx * cosA + dy * sinA;
    const wave = (fbm1D(along * 0.015 * opts.scale, seed, 2) - 0.5) * 4.5;
    const perp = Math.abs(-dx * sinA + dy * cosA + wave);
    if (perp < slitHalf) return 0;

    const bandDist = clamp((perp - slitHalf) / (maxSpan * 0.72), 0, 1);
    // High density near the white slit, fading outward with stippled sand grain
    const envelope = smoothstep(1.0, 0.04, bandDist) * (0.28 + dens * 0.62);
    const grain = hashInt2(x, y, seed + 31);
    const cloud = fbm2D(nx * 6 * opts.scale, ny * 6 * opts.scale, seed + 17, 3);
    const tone = clamp(envelope * (0.72 + cloud * 0.42), 0, 0.92);
    return grain < tone ? clamp(0.45 + tone * 0.55, 0, 1) : tone * 0.25;
  });
}

function drawCloudGauze(ctx, w, h, opts) {
  const seed = opts.seed;
  const cx = opts.center.x;
  const cy = opts.center.y;
  const dens = opts.density;
  const freq = 4.2 * opts.scale;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const dx = (nx - cx) * 1.48;
    const dy = (ny - cy) * 1.48;
    const radial = Math.hypot(dx, dy);
    const cloud = fbm2D(nx * freq, ny * freq, seed, 4);
    const fineCloud = fbm2D(nx * freq * 2.8 + 4.3, ny * freq * 2.8 - 2.1, seed + 29, 3);
    const vignette = radial + (cloud - 0.5) * 0.34 + (fineCloud - 0.5) * 0.14 + (dens - 0.75) * 0.35;

    const solidEdge = smoothstep(0.68, 0.96, vignette);
    const mistStrength = smoothstep(0.26, 0.85, vignette);
    const grain = hashInt2(x, y, seed + 71);
    const dot = grain < mistStrength * 0.88 ? 1 : 0;
    return Math.max(solidEdge, dot * mistStrength, mistStrength * 0.45);
  });
}

function drawUneasyMist(ctx, w, h, opts) {
  const seed = opts.seed;
  const freq = 3.2 * opts.scale;
  const bias = (opts.density - 0.55) * 0.36;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const aspect = w / Math.max(1, h);
    const wx = nx * freq * aspect + (fbm2D(nx * 2.4, ny * 2.4, seed + 3, 3) - 0.5) * 0.65;
    const wy = ny * freq + (fbm2D(nx * 2.4 + 8.2, ny * 2.4 + 1.9, seed + 13, 3) - 0.5) * 0.65;
    const mist = clamp(fbm2D(wx, wy, seed, 4) + bias, 0, 1);

    // Soft cloudy mist with scattered coarse grain speckles (PB0004 style)
    const blotch = fbm2D(nx * freq * 5.2, ny * freq * 5.2, seed + 61, 2);
    const speck = smoothstep(0.62, 0.76, blotch);
    const grain = hashInt2(x, y, seed + 131);

    let d = smoothstep(0.18, 0.86, mist) * (0.68 + opts.density * 0.28);
    d = clamp(d - speck * 0.24 + (blotch < 0.35 ? 0.14 : 0), 0, 0.96);
    if (grain < 0.3 && d > 0.12 && d < 0.88) d = clamp(d + (grain - 0.15) * 0.4, 0, 1);
    return d;
  });
}

function drawMottledGrad(ctx, w, h, opts) {
  const seed = opts.seed;
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const freq = 5.4 * opts.scale;
  const dens = opts.density;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const aspect = w / Math.max(1, h);
    const gx = nx - 0.5;
    const gy = ny - 0.5;
    const gradCoord = (gx * sinA + gy * cosA) + 0.5; // default angle=0 -> top dark (0), bottom light (1)
    const base = 1.0 - gradCoord;

    const n1 = fbm2D(nx * freq * aspect, ny * freq, seed, 4);
    const n2 = fbm2D(nx * freq * aspect * 2.6 + 5.1, ny * freq * 2.6, seed + 37, 3);
    const mottled = n1 * 0.65 + n2 * 0.35;
    const val = base * 0.85 + mottled * 0.72 + (dens - 0.7) * 0.35;

    // Cloud-like mottled threshold with soft feathered rim
    const cloudVal = smoothstep(0.58, 0.84, val);
    const speck = smoothstep(0.52, 0.62, val) * smoothstep(0.55, 0.75, n2);
    return Math.max(cloudVal, speck * 0.85);
  });
}

function drawWatercolorHatchMist(ctx, w, h, opts) {
  const seed = opts.seed;
  const freq = 3.2 * opts.scale;
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const pitch = Math.max(3, 5.2 / opts.scale);
  const dens = opts.density;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const aspect = w / Math.max(1, h);
    const f = fbm2D(nx * freq * aspect, ny * freq, seed, 4);
    const wash = smoothstep(0.28, 0.86, f + (dens - 0.45) * 0.35) * (0.28 + dens * 0.38);

    // Subtle fine stipple + soft cross-hatch texture inside wash
    const u = x * cosA + y * sinA;
    const v = -x * sinA + y * cosA;
    const gu = Math.abs(((u / pitch) % 1 + 1) % 1 - 0.5);
    const gv = Math.abs(((v / pitch) % 1 + 1) % 1 - 0.5);
    const hatch = (gu < 0.14 || gv < 0.14) ? 0.18 : 0;
    const grain = hashInt2(x, y, seed + 53) < wash * 1.1 ? 0.24 : 0;
    return clamp(wash * 0.72 + wash * (hatch + grain), 0, 0.85);
  });
}

function drawMarbleSwirl(ctx, w, h, opts) {
  const seed = opts.seed;
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const freq = 1.9 * opts.scale;
  const cx = opts.center.x, cy = opts.center.y;
  const maxDark = 0.18 + opts.density * 0.34;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const aspect = w / Math.max(1, h);
    const px = (nx - cx) * aspect;
    const py = ny - cy;
    const rx = px * cosA - py * sinA;
    const ry = px * sinA + py * cosA;

    const qx = fbm2D(rx * freq + 1.2, ry * freq + 3.4, seed, 3);
    const qy = fbm2D(rx * freq + 5.7, ry * freq + 8.1, seed + 19, 3);
    const wx = rx * freq + (qx - 0.5) * 3.1;
    const wy = ry * freq + (qy - 0.5) * 3.1;
    const warp = fbm2D(wx, wy, seed + 43, 3);

    // Crisp layered marbling bands like ink floated on water (image 6 top-left)
    const phase = (rx * 2.4 + ry * 1.4 + warp * 5.6) * Math.PI;
    const s1 = Math.sin(phase);
    const s2 = Math.sin(phase * 2.0 + 1.1);
    const band1 = smoothstep(-0.12, 0.12, s1);
    const band2 = smoothstep(0.22, 0.42, s2);
    return clamp((band1 * 0.58 + band2 * 0.42) * maxDark, 0, 1);
  });
}

function drawBlackSnow(ctx, w, h, opts) {
  const seed = opts.seed;
  const freq = 5.5 * opts.scale;
  const dens = opts.density;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const aspect = w / Math.max(1, h);
    const rise = ny + (dens - 0.7) * 0.28;
    const clump = fbm2D(nx * freq * aspect, ny * freq, seed, 4);
    const fine = fbm2D(nx * freq * aspect * 3.2, ny * freq * 3.2, seed + 29, 3);
    const heightMask = smoothstep(0.22, 0.88, rise + (clump - 0.5) * 0.42);
    const snowHole = smoothstep(0.68, 0.82, fine) * smoothstep(0.35, 0.95, ny);
    const grain = hashInt2(x, y, seed + 67);
    const upperSpray = (ny > 0.14 && ny < 0.65 && grain < heightMask * 0.45 && fine > 0.52) ? 1 : 0;

    let d = Math.max(smoothstep(0.45, 0.82, heightMask), upperSpray);
    if (snowHole > 0.2 && d > 0.5) d = clamp(d - snowHole * 0.95, 0, 1);
    return d;
  });
}

function drawKiraHatch(ctx, w, h, opts) {
  const seed = opts.seed;
  const cx = opts.center.x, cy = opts.center.y;
  const freq = 3.0 * opts.scale;
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const pitch = Math.max(3.5, 5.5 / opts.scale);
  const dens = opts.density;

  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const distFromLight = Math.hypot((nx - cx) * 1.1, (ny - cy) * 1.1);
    const f = fbm2D(nx * freq, ny * freq, seed, 4);
    const glowMask = smoothstep(0.18, 1.05, distFromLight * 0.65 + (1 - f) * 0.45);
    const baseSoft = glowMask * (0.14 + dens * 0.42);

    const u = x * cosA + y * sinA;
    const v = -x * sinA + y * cosA;
    const gu = Math.abs(((u / pitch) % 1 + 1) % 1 - 0.5);
    const gv = Math.abs(((v / pitch) % 1 + 1) % 1 - 0.5);
    const hatch = (gu < 0.12 || gv < 0.12) ? 1 : 0;
    const sparkle = hashInt2(x, y, seed + 91) > 0.985 ? -0.15 : 0;

    return clamp(baseSoft * (0.55 + hatch * 0.65) + sparkle, 0, 0.65);
  });
}

function drawNoiseSplatter(ctx, w, h, opts) {
  const seed = opts.seed;
  const rng = mulberry32(seed);
  const { paper, ink } = resolveColors(opts);
  const dens = opts.density;

  // Base dark ink with dense grunge texture
  renderPixelField(ctx, w, h, opts, (x, y, nx, ny) => {
    const streak = fbm1D(nx * 65 * opts.scale, seed + 7, 3);
    const blotch = fbm2D(nx * 9 * opts.scale, ny * 6 * opts.scale, seed + 23, 3);
    const grain = hashInt2(x, y, seed + 47);
    const scratch = streak < 0.24 && grain < 0.72 ? 0.15 : 1.0;
    const holes = blotch > 0.76 ? 0.2 : 1.0;
    return clamp(Math.min(scratch, holes) * (0.5 + dens * 0.65), 0.15, 1.0);
  });

  // Heavy white splatters and vertical noise scratches
  const paperCss = rgbStr(paper);
  const inkCss = rgbStr(ink);
  const diag = Math.hypot(w, h);

  ctx.save();
  // Vertical scratches
  const streakCount = Math.round(45 * opts.scale);
  ctx.strokeStyle = paperCss;
  for (let i = 0; i < streakCount; i++) {
    const sx = rng() * w;
    const sy0 = rng() * h * 0.6;
    const sy1 = sy0 + (0.2 + rng() * 0.8) * h;
    ctx.lineWidth = (0.6 + rng() * 2.4) * (diag / 700);
    ctx.globalAlpha = 0.65 + rng() * 0.35;
    ctx.beginPath();
    ctx.moveTo(sx, sy0);
    ctx.lineTo(sx + (rng() - 0.5) * 4, sy1);
    ctx.stroke();
  }

  // Splatter drops
  const dropCount = Math.round((45 + dens * 55) * opts.scale);
  ctx.fillStyle = paperCss;
  for (let i = 0; i < dropCount; i++) {
    const dx = rng() * w;
    const dy = rng() * h;
    const r = (1.5 + Math.pow(rng(), 2.2) * 18) * (diag / 650) / Math.sqrt(opts.scale);
    ctx.globalAlpha = 0.85 + rng() * 0.15;
    ctx.beginPath();
    ctx.arc(dx, dy, r, 0, Math.PI * 2);
    ctx.fill();
  }

  // Some dark counter-dots inside large white drops
  ctx.fillStyle = inkCss;
  const darkDrops = Math.round(18 * opts.scale);
  for (let i = 0; i < darkDrops; i++) {
    const dx = rng() * w;
    const dy = rng() * h;
    const r = (1.2 + rng() * 5) * (diag / 700);
    ctx.globalAlpha = 0.85;
    ctx.beginPath();
    ctx.arc(dx, dy, r, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

// ============================================================================
// Vector / Brush Stroke Presets
// ============================================================================

function drawEraseRadial(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const diag = Math.hypot(w, h);
  const baseRadius = diag * (0.1 + (1 - opts.density) * 0.22);

  // Fill dark ink base
  ctx.fillStyle = rgbStr(ink);
  ctx.fillRect(0, 0, w, h);

  // Overlapping tapered white radial spikes carving out from near center (jagged burst, no hard circle edge)
  const rays = Math.round(300 * opts.scale);
  ctx.fillStyle = rgbStr(paper);
  const angleOffset = (opts.angle * Math.PI) / 180;
  for (let i = 0; i < rays; i++) {
    const a = angleOffset + (i / rays) * Math.PI * 2 + (rng() - 0.5) * 0.015;
    const isLong = rng() < 0.36;
    const outerR = baseRadius * (0.75 + rng() * 0.45) + diag * (isLong ? 0.34 + rng() * 0.52 : 0.06 + rng() * 0.24);
    const innerR = baseRadius * (0.12 + rng() * 0.35);
    const halfAng = (0.008 + rng() * 0.024) / Math.sqrt(opts.scale);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a - halfAng) * innerR, cy + Math.sin(a - halfAng) * innerR);
    ctx.lineTo(cx + Math.cos(a) * outerR, cy + Math.sin(a) * outerR);
    ctx.lineTo(cx + Math.cos(a + halfAng) * innerR, cy + Math.sin(a + halfAng) * innerR);
    ctx.closePath();
    ctx.fill();
  }

  // Fine white erase scratches further out
  ctx.strokeStyle = rgbStr(paper);
  const scratchCount = Math.round(180 * opts.scale);
  for (let i = 0; i < scratchCount; i++) {
    const a = rng() * Math.PI * 2;
    const r0 = baseRadius * (0.45 + rng() * 0.9);
    const r1 = r0 + diag * (0.08 + rng() * 0.36);
    ctx.lineWidth = (0.5 + rng() * 1.3) * (diag / 700);
    ctx.globalAlpha = 0.72 + rng() * 0.28;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
    ctx.lineTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;

  // Small inner bright core blended organically inside spikes
  ctx.fillStyle = rgbStr(paper);
  ctx.beginPath();
  ctx.arc(cx, cy, baseRadius * 0.36, 0, Math.PI * 2);
  ctx.fill();
}

function drawEraseSlash(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const nx = -sinA, ny = cosA;
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const diag = Math.hypot(w, h);
  const shift = (opts.density - 0.5) * diag * 0.32;

  // Soft gradient from ink (upper-left) to paper (lower-right) so slash strokes bridge cleanly
  const g = ctx.createLinearGradient(
    cx - nx * diag * 0.55 + nx * shift, cy - ny * diag * 0.55 + ny * shift,
    cx + nx * diag * 0.55 + nx * shift, cy + ny * diag * 0.55 + ny * shift
  );
  g.addColorStop(0, rgbStr(ink));
  g.addColorStop(0.32, rgbStr(ink));
  g.addColorStop(0.68, rgbStr(paper));
  g.addColorStop(1, rgbStr(paper));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);

  // Dense tapered diagonal slash strokes bridging dark and light
  const count = Math.round(420 * opts.scale);
  for (let i = 0; i < count; i++) {
    const along = (rng() - 0.5) * diag * 1.9;
    const across = (rng() - 0.5) * diag * 0.95 + shift;
    const t = clamp((across - shift) / (diag * 0.55) + 0.5, 0, 1);
    const isWhite = rng() < (0.18 + t * 0.72);
    const len = (0.14 + rng() * 0.52) * diag;
    const px = cx + cosA * along + nx * across;
    const py = cy + sinA * along + ny * across;
    ctx.strokeStyle = isWhite ? rgbStr(paper) : rgbStr(ink);
    ctx.lineWidth = (0.6 + rng() * 2.0) * (diag / 700);
    ctx.globalAlpha = 0.75 + rng() * 0.25;
    ctx.beginPath();
    ctx.moveTo(px - cosA * len * 0.5, py - sinA * len * 0.5);
    ctx.lineTo(px + cosA * len * 0.5, py + sinA * len * 0.5);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
}

function drawEraseHatch35(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const diag = Math.hypot(w, h);
  const clearR = diag * (0.18 + (1 - opts.density) * 0.25);

  ctx.fillStyle = rgbStr(ink);
  ctx.fillRect(0, 0, w, h);

  // Soft white erase center
  const g = ctx.createRadialGradient(cx, cy, clearR * 0.14, cx, cy, clearR * 1.4);
  g.addColorStop(0, rgbStr(paper, 1));
  g.addColorStop(0.5, rgbStr(paper, 0.92));
  g.addColorStop(1, rgbStr(paper, 0));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);

  // Fine multi-angle 35mm cross-hatching strokes bridging the dark-to-white transition
  const baseAng = (opts.angle * Math.PI) / 180;
  const angles = [baseAng, baseAng + Math.PI * 0.24, baseAng + Math.PI * 0.5, baseAng + Math.PI * 0.75];
  const step = Math.max(2.6, (diag / 145) / opts.scale);

  for (let pass = 0; pass < angles.length; pass++) {
    const a = angles[pass];
    const cosA = Math.cos(a), sinA = Math.sin(a);
    const nx = -sinA, ny = cosA;
    const isLightStroke = pass % 2 === 0;
    ctx.strokeStyle = isLightStroke ? rgbStr(paper) : rgbStr(ink);
    ctx.lineWidth = (0.45 + (pass === 0 ? 0.3 : 0.15)) * (diag / 700);
    ctx.globalAlpha = 0.72;

    for (let d = -diag; d <= diag; d += step) {
      const jitter = (rng() - 0.5) * step * 0.7;
      const ox = cx + nx * (d + jitter);
      const oy = cy + ny * (d + jitter);
      const segments = 9;
      const segSpan = (diag * 1.45) / segments;
      for (let s = 0; s < segments; s++) {
        const t0 = -diag * 0.72 + s * segSpan + rng() * segSpan * 0.45;
        const t1 = t0 + segSpan * (0.28 + rng() * 0.48);
        const mx = ox + cosA * ((t0 + t1) * 0.5);
        const my = oy + sinA * ((t0 + t1) * 0.5);
        const dist = Math.hypot(mx - cx, my - cy);
        if (isLightStroke && dist > clearR * 1.55) continue;
        if (!isLightStroke && dist < clearR * 0.42) continue;
        if (rng() < 0.18) continue;
        ctx.beginPath();
        ctx.moveTo(ox + cosA * t0, oy + sinA * t0);
        ctx.lineTo(ox + cosA * t1, oy + sinA * t1);
        ctx.stroke();
      }
    }
  }
  ctx.globalAlpha = 1;
}

function drawGloomyDrip(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const diag = Math.hypot(w, h);

  ctx.fillStyle = rgbStr(paper);
  ctx.fillRect(0, 0, w, h);

  const count = Math.round((20 + opts.density * 22) * opts.scale);
  ctx.strokeStyle = rgbStr(ink);
  ctx.fillStyle = rgbStr(ink);
  ctx.lineCap = 'round';

  for (let i = 0; i < count; i++) {
    const baseX = ((i + 0.15 + rng() * 0.7) / count) * w;
    const thickness = (2.2 + rng() * 5.2) * (diag / 650) / Math.sqrt(opts.scale);
    const lenRatio = 0.16 + rng() * (0.58 + opts.density * 0.24);
    const endY = Math.min(h * 0.96, lenRatio * h);
    const startY = rng() < 0.25 ? rng() * h * 0.15 : -2;

    ctx.lineWidth = thickness;
    ctx.beginPath();
    ctx.moveTo(baseX, startY);
    const segs = 6;
    let curX = baseX;
    for (let s = 1; s <= segs; s++) {
      const py = startY + ((endY - startY) * s) / segs;
      curX = baseX + (rng() - 0.5) * thickness * 0.65;
      ctx.lineTo(curX, py);
    }
    ctx.stroke();

    // Slightly bulbous ink drip tip
    if (rng() < 0.7) {
      ctx.beginPath();
      ctx.arc(curX, endY, thickness * (0.55 + rng() * 0.25), 0, Math.PI * 2);
      ctx.fill();
    }
  }
}

function drawMenaceHatch(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const diag = Math.hypot(w, h);

  ctx.fillStyle = rgbStr(paper);
  ctx.fillRect(0, 0, w, h);

  const clusterCount = Math.round((18 + opts.density * 22) * opts.scale);
  const baseRad = (opts.angle * Math.PI) / 180;
  ctx.strokeStyle = rgbStr(ink);
  ctx.lineCap = 'round';

  for (let c = 0; c < clusterCount; c++) {
    const cx = rng() * w;
    const cy = rng() * h;
    const ang = baseRad + (rng() - 0.5) * 0.95;
    const cosA = Math.cos(ang), sinA = Math.sin(ang);
    const nx = -sinA, ny = cosA;
    const linesInCluster = Math.round(7 + rng() * 10);
    const spacing = (2.6 + rng() * 2.0) * (diag / 650) / Math.sqrt(opts.scale);
    const clusterLen = (0.08 + rng() * 0.16) * diag;

    ctx.lineWidth = (0.7 + rng() * 0.8) * (diag / 700);
    ctx.globalAlpha = 0.55 + rng() * 0.4;
    for (let k = 0; k < linesInCluster; k++) {
      const offset = (k - linesInCluster * 0.5) * spacing + (rng() - 0.5) * 0.8;
      const l = clusterLen * (0.55 + rng() * 0.6);
      const sx = cx + nx * offset - cosA * l * 0.5 + (rng() - 0.5) * 4;
      const sy = cy + ny * offset - sinA * l * 0.5 + (rng() - 0.5) * 4;
      const ex = sx + cosA * l;
      const ey = sy + sinA * l;
      ctx.beginPath();
      ctx.moveTo(sx, sy);
      ctx.quadraticCurveTo((sx + ex) * 0.5 + nx * (rng() - 0.5) * 5, (sy + ey) * 0.5 + ny * (rng() - 0.5) * 5, ex, ey);
      ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;
}

function drawEerieLines(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const diag = Math.hypot(w, h);
  const clearR = diag * (0.15 + (1 - opts.density) * 0.14);

  ctx.fillStyle = rgbStr(paper);
  ctx.fillRect(0, 0, w, h);

  // Dense wavy bundles of fine ink hatching curving inward from the edges toward center (image 3 bottom-left)
  const bundleCount = Math.round((42 + opts.density * 24) * opts.scale);
  ctx.strokeStyle = rgbStr(ink);
  ctx.lineCap = 'round';

  for (let b = 0; b < bundleCount; b++) {
    const baseAngle = (b / bundleCount) * Math.PI * 2 + (rng() - 0.5) * 0.22;
    const outerR = diag * (0.65 + rng() * 0.4);
    const innerR = clearR * (0.62 + rng() * 1.15);
    const swirl = (rng() - 0.5) * 0.65;
    const waveAmp = (0.03 + rng() * 0.08) * diag;
    const linesPerBundle = Math.round(9 + rng() * 10);
    const spread = (2.1 + rng() * 2.0) * (diag / 650) / Math.sqrt(opts.scale);

    for (let l = 0; l < linesPerBundle; l++) {
      const lateral = (l - linesPerBundle * 0.5) * spread;
      const a0 = baseAngle + swirl;
      const a1 = baseAngle - swirl * 0.5;
      const perpX = -Math.sin(baseAngle);
      const perpY = Math.cos(baseAngle);

      const segOuter = outerR * (0.85 + rng() * 0.2);
      const segInner = innerR * (0.85 + rng() * 0.35);
      const x0 = cx + Math.cos(baseAngle) * segOuter + perpX * lateral;
      const y0 = cy + Math.sin(baseAngle) * segOuter + perpY * lateral;
      const x1 = cx + Math.cos(baseAngle) * segInner + perpX * lateral * 0.5;
      const y1 = cy + Math.sin(baseAngle) * segInner + perpY * lateral * 0.5;

      const rMid1 = segInner + (segOuter - segInner) * 0.66;
      const rMid2 = segInner + (segOuter - segInner) * 0.33;
      const c1x = cx + Math.cos(a0) * rMid1 + perpX * (lateral + waveAmp);
      const c1y = cy + Math.sin(a0) * rMid1 + perpY * (lateral + waveAmp);
      const c2x = cx + Math.cos(a1) * rMid2 + perpX * (lateral * 0.7 - waveAmp * 0.75);
      const c2y = cy + Math.sin(a1) * rMid2 + perpY * (lateral * 0.7 - waveAmp * 0.75);

      ctx.lineWidth = (0.35 + rng() * 0.52) * (diag / 700);
      ctx.globalAlpha = 0.45 + rng() * 0.45;
      ctx.beginPath();
      ctx.moveTo(x0, y0);
      ctx.bezierCurveTo(c1x, c1y, c2x, c2y, x1, y1);
      ctx.stroke();
    }
  }
  ctx.globalAlpha = 1;

  // Soft inner paper clear-out around center focus
  const g = ctx.createRadialGradient(cx, cy, clearR * 0.4, cx, cy, clearR * 1.45);
  g.addColorStop(0, rgbStr(paper, 0.98));
  g.addColorStop(0.55, rgbStr(paper, 0.76));
  g.addColorStop(1, rgbStr(paper, 0));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);
}

function drawFlashBurst(ctx, cx, cy, radius, spikeCount, paperCss, rng) {
  // Subtle tight radial glow
  const g = ctx.createRadialGradient(cx, cy, radius * 0.04, cx, cy, radius * 0.72);
  g.addColorStop(0, paperCss);
  g.addColorStop(0.32, paperCss);
  g.addColorStop(1, 'rgba(255,255,255,0)');
  ctx.fillStyle = g;
  ctx.beginPath();
  ctx.arc(cx, cy, radius * 0.72, 0, Math.PI * 2);
  ctx.fill();

  // Sharp needle-like starburst spikes (image 6 bottom-left style)
  ctx.fillStyle = paperCss;
  const totalSpikes = Math.round(spikeCount * 1.45);
  for (let i = 0; i < totalSpikes; i++) {
    const a = (i / totalSpikes) * Math.PI * 2 + (rng() - 0.5) * 0.03;
    const isMajor = i % 4 === 0 || rng() < 0.22;
    const tipR = radius * (isMajor ? 0.95 + rng() * 0.7 : 0.38 + rng() * 0.42);
    const halfW = (isMajor ? 0.032 : 0.016) * (0.7 + rng() * 0.5);
    const rootR = radius * 0.08;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a - halfW) * rootR, cy + Math.sin(a - halfW) * rootR);
    ctx.lineTo(cx + Math.cos(a) * tipR, cy + Math.sin(a) * tipR);
    ctx.lineTo(cx + Math.cos(a + halfW) * rootR, cy + Math.sin(a + halfW) * rootR);
    ctx.closePath();
    ctx.fill();
  }

  ctx.beginPath();
  ctx.arc(cx, cy, radius * 0.14, 0, Math.PI * 2);
  ctx.fill();
}

function drawBoltBranch(ctx, x0, y0, x1, y1, depth, width, rng) {
  const segs = depth === 0 ? 10 : 5;
  const dx = x1 - x0;
  const dy = y1 - y0;
  const len = Math.hypot(dx, dy);
  const nx = -dy / Math.max(1, len);
  const ny = dx / Math.max(1, len);

  ctx.lineWidth = width;
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  const pts = [[x0, y0]];
  for (let i = 1; i < segs; i++) {
    const t = i / segs;
    const jitter = (rng() - 0.5) * len * 0.18;
    const px = x0 + dx * t + nx * jitter;
    const py = y0 + dy * t + ny * jitter;
    pts.push([px, py]);
    ctx.lineTo(px, py);
  }
  ctx.lineTo(x1, y1);
  ctx.stroke();

  if (depth < 1) {
    for (let i = 2; i < pts.length - 1; i += 2) {
      if (rng() < 0.68) {
        const [bx, by] = pts[i];
        const bAng = Math.atan2(dy, dx) + (rng() < 0.5 ? 1 : -1) * (0.45 + rng() * 0.6);
        const bLen = len * (0.28 + rng() * 0.34);
        drawBoltBranch(ctx, bx, by, bx + Math.cos(bAng) * bLen, by + Math.sin(bAng) * bLen, depth + 1, Math.max(0.7, width * 0.52), rng);
      }
    }
  }
}

function drawLightningFlash(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed);
  const diag = Math.hypot(w, h);
  const paperCss = rgbStr(paper);

  ctx.fillStyle = rgbStr(ink);
  ctx.fillRect(0, 0, w, h);

  // Lightning bolts branching across panel
  ctx.strokeStyle = paperCss;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'miter';
  const boltCount = Math.max(2, Math.round((2 + opts.density * 2) * opts.scale));
  for (let i = 0; i < boltCount; i++) {
    const x0 = rng() < 0.5 ? rng() * w : (rng() < 0.5 ? 0 : w);
    const y0 = rng() * h * 0.35;
    const x1 = w * (0.1 + rng() * 0.8);
    const y1 = h * (0.45 + rng() * 0.55);
    drawBoltBranch(ctx, x0, y0, x1, y1, 0, (2.2 + rng() * 1.8) * (diag / 700), rng);
  }

  // Primary flash at user-controlled center + 2 secondary flashes around
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  drawFlashBurst(ctx, cx, cy, diag * 0.22 * (0.75 + opts.density * 0.35), Math.round(44 * opts.scale), paperCss, rng);

  const subFlashes = [
    [w * (0.78 - (opts.center.x - 0.5) * 0.4), h * 0.24, 0.16],
    [w * 0.16, h * 0.78, 0.15]
  ];
  for (const [sx, sy, rScale] of subFlashes) {
    drawFlashBurst(ctx, sx, sy, diag * rScale, Math.round(34 * opts.scale), paperCss, rng);
  }
}

function drawFlashCutoutWindow(ctx, w, h, opts) {
  const { paper, ink } = resolveColors(opts);
  const rng = mulberry32(opts.seed + 313);
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const diag = Math.hypot(w, h);

  // White radial flash cutout window + crisp manga speed/focus needles
  const rx = Math.max(w, h) * opts.cutout_radius * 0.66;
  const ry = Math.max(w, h) * opts.cutout_radius * 0.94;

  // Soft white mask inside ellipse
  ctx.fillStyle = rgbStr(paper);
  ctx.save();
  ctx.translate(cx, cy);
  ctx.scale(1, ry / Math.max(1, rx));
  ctx.beginPath();
  ctx.arc(0, 0, rx * 0.94, 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();

  // Jagged white flash petals around the ellipse edge
  const petalCount = 88;
  ctx.fillStyle = rgbStr(paper);
  for (let i = 0; i < petalCount; i++) {
    const a = (i / petalCount) * Math.PI * 2;
    const spikeOut = 1.0 + rng() * 0.28;
    const da = (Math.PI / petalCount) * 0.9;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a - da) * rx * 0.8, cy + Math.sin(a - da) * ry * 0.8);
    ctx.lineTo(cx + Math.cos(a) * rx * spikeOut, cy + Math.sin(a) * ry * spikeOut);
    ctx.lineTo(cx + Math.cos(a + da) * rx * 0.8, cy + Math.sin(a + da) * ry * 0.8);
    ctx.closePath();
    ctx.fill();
  }

  // Sharp fine focus needles radiating outward (controlled independently by cutout_scale)
  const rayCount = Math.max(16, Math.round(210 * opts.cutout_scale));
  ctx.fillStyle = rgbStr(ink);
  for (let i = 0; i < rayCount; i++) {
    const a = (i / rayCount) * Math.PI * 2 + (rng() - 0.5) * 0.012;
    const innerScale = 0.82 + rng() * 0.24;
    const outerScale = 1.25 + rng() * 1.45;
    const innerX = cx + Math.cos(a) * rx * innerScale;
    const innerY = cy + Math.sin(a) * ry * innerScale;
    const outerX = cx + Math.cos(a) * rx * outerScale;
    const outerY = cy + Math.sin(a) * ry * outerScale;
    const halfBase = (0.0014 + (i % 7 === 0 ? 0.0055 : rng() * 0.0028)) * diag;
    const px = -Math.sin(a) * halfBase;
    const py = Math.cos(a) * halfBase;

    ctx.beginPath();
    ctx.moveTo(innerX, innerY);
    ctx.lineTo(outerX + px, outerY + py);
    ctx.lineTo(outerX - px, outerY - py);
    ctx.closePath();
    ctx.fill();
  }
}

function drawHalftoneFlash(ctx, w, h, opts) {
  // 1. Fine crisp halftone dots across whole panel via fast pixel-field (controlled by scale & density)
  const pitch = Math.max(3.5, Math.min(w, h) * 0.032 / opts.scale);
  const rad = (opts.angle * Math.PI) / 180;
  const cosA = Math.cos(rad), sinA = Math.sin(rad);
  const dotR = pitch * (0.18 + opts.density * 0.16);
  const ox = w * 0.5, oy = h * 0.5;
  renderPixelField(ctx, w, h, opts, (x, y) => {
    const dx = x - ox, dy = y - oy;
    const u = dx * cosA + dy * sinA;
    const v = -dx * sinA + dy * cosA;
    const gu = ((u / pitch) % 1 + 1) % 1 - 0.5;
    const gv = ((v / pitch) % 1 + 1) % 1 - 0.5;
    const dist = Math.hypot(gu, gv) * pitch;
    return smoothstep(dotR + 0.55, dotR - 0.55, dist);
  });

  // 2. White radial flash cutout window + crisp manga speed/focus needles (controlled by cutout_scale)
  drawFlashCutoutWindow(ctx, w, h, opts);
}

function drawFlashOnly(ctx, w, h, opts) {
  const { paper } = resolveColors(opts);
  ctx.fillStyle = rgbStr(paper);
  ctx.fillRect(0, 0, w, h);
  drawFlashCutoutWindow(ctx, w, h, opts);
}

// ============================================================================
// Common Cutout / White-Erase Overlay (applies over any preset background)
// ============================================================================

function applyCutoutOverlay(ctx, w, h, opts) {
  if (!opts.cutout || opts.cutout === 'none') return;
  const { paper, ink } = resolveColors(opts);
  const cx = opts.center.x * w;
  const cy = opts.center.y * h;
  const diag = Math.hypot(w, h);
  const r = diag * opts.cutout_radius * 0.65;
  const paperCss = rgbStr(paper);
  const inkCss = rgbStr(ink);
  const rng = mulberry32(opts.seed + 777);

  if (opts.cutout === 'soft_vignette') {
    const g = ctx.createRadialGradient(cx, cy, r * 0.15, cx, cy, r * 1.15);
    g.addColorStop(0, rgbStr(paper, 0.98));
    g.addColorStop(0.55, rgbStr(paper, 0.78));
    g.addColorStop(1, rgbStr(paper, 0));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    return;
  }

  if (opts.cutout === 'flash') {
    drawFlashCutoutWindow(ctx, w, h, opts);
    return;
  }

  if (opts.cutout === 'radial_flash') {
    drawFlashBurst(ctx, cx, cy, r * 1.28, Math.max(18, Math.round(72 * opts.cutout_scale)), paperCss, rng);
    ctx.strokeStyle = inkCss;
    const rays = Math.max(12, Math.round(64 * opts.cutout_scale));
    for (let i = 0; i < rays; i++) {
      const a = (i / rays) * Math.PI * 2 + (rng() - 0.5) * 0.02;
      const r0 = r * (0.72 + rng() * 0.18);
      const r1 = r * (1.2 + rng() * 0.9);
      ctx.lineWidth = (0.6 + (i % 4 === 0 ? 1.2 : 0.4)) * (diag / 700);
      ctx.globalAlpha = 0.65;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
      ctx.lineTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    return;
  }

  if (opts.cutout === 'slash') {
    const rad = ((opts.angle || -28) * Math.PI) / 180;
    const cosA = Math.cos(rad), sinA = Math.sin(rad);
    const nx = -sinA, ny = cosA;
    const slashes = 90;
    ctx.strokeStyle = paperCss;
    ctx.lineCap = 'round';
    for (let i = 0; i < slashes; i++) {
      const off = (rng() - 0.5) * r * 1.6;
      const along = (rng() - 0.5) * r * 0.6;
      const len = r * (0.9 + rng() * 1.1);
      const px = cx + cosA * along + nx * off;
      const py = cy + sinA * along + ny * off;
      ctx.lineWidth = (1.5 + rng() * 4.5) * (diag / 650);
      ctx.globalAlpha = 0.72 + rng() * 0.25;
      ctx.beginPath();
      ctx.moveTo(px - cosA * len * 0.5, py - sinA * len * 0.5);
      ctx.lineTo(px + cosA * len * 0.5, py + sinA * len * 0.5);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }
}

// ============================================================================
// Basic Presets Canvas Rendering (Legacy + Palette/Cutout-Aware)
// ============================================================================

function drawBasicPreset(ctx, type, w, h, opts, hasCustom) {
  const { paper, ink } = resolveColors(opts);
  const paperCss = rgbStr(paper);
  const inkCss = rgbStr(ink);

  if (type === 'white') {
    ctx.fillStyle = hasCustom ? paperCss : '#fffefa';
    ctx.fillRect(0, 0, w, h);
    return;
  }

  if (type === 'night') {
    if (!hasCustom) {
      const g = ctx.createLinearGradient(0, 0, 0, h);
      g.addColorStop(0, '#20232d');
      g.addColorStop(1, '#606372');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      return;
    }
    const rad = (opts.angle * Math.PI) / 180;
    const cx = w * 0.5, cy = h * 0.5, span = Math.max(w, h) * 0.6;
    const g = ctx.createLinearGradient(cx - Math.sin(rad) * span, cy - Math.cos(rad) * span, cx + Math.sin(rad) * span, cy + Math.cos(rad) * span);
    const darkTop = [Math.round(paper[0] * 0.13 + ink[0] * 0.87), Math.round(paper[1] * 0.14 + ink[1] * 0.86), Math.round(paper[2] * 0.18 + ink[2] * 0.82)];
    const darkBot = [Math.round(paper[0] * 0.38 + ink[0] * 0.62), Math.round(paper[1] * 0.39 + ink[1] * 0.61), Math.round(paper[2] * 0.45 + ink[2] * 0.55)];
    g.addColorStop(0, rgbStr(darkTop));
    g.addColorStop(1, rgbStr(darkBot));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    return;
  }

  if (type === 'gradient') {
    if (!hasCustom) {
      const g = ctx.createLinearGradient(0, 0, w * 0.35, h);
      g.addColorStop(0, '#dfdedb');
      g.addColorStop(0.7, '#fffefa');
      g.addColorStop(1, '#fffefa');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, w, h);
      return;
    }
    const rad = (opts.angle * Math.PI) / 180;
    const cx = w * 0.5, cy = h * 0.5, span = Math.max(w, h) * 0.65;
    const g = ctx.createLinearGradient(cx - Math.sin(rad) * span, cy - Math.cos(rad) * span, cx + Math.sin(rad) * span, cy + Math.cos(rad) * span);
    const shade = [
      Math.round(paper[0] + (ink[0] - paper[0]) * opts.density * 0.5),
      Math.round(paper[1] + (ink[1] - paper[1]) * opts.density * 0.5),
      Math.round(paper[2] + (ink[2] - paper[2]) * opts.density * 0.5)
    ];
    g.addColorStop(0, rgbStr(shade));
    g.addColorStop(0.75, paperCss);
    g.addColorStop(1, paperCss);
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    return;
  }

  if (type === 'tone') {
    if (!hasCustom) {
      const step = Math.max(3, Math.round(4 * Math.max(1, Math.min(w, h) / 280)));
      const r = Math.max(0.75, step * 0.2);
      const pw = Math.max(1, Math.round(w));
      const ph = Math.max(1, Math.round(h));
      const imgData = ctx.createImageData(pw, ph);
      const buf = imgData.data;
      for (let y = 0; y < ph; y++) {
        const my = (y % step) + 0.5 - step * 0.5;
        const rowOff = y * pw * 4;
        for (let x = 0; x < pw; x++) {
          const mx = (x % step) + 0.5 - step * 0.5;
          const dist = Math.hypot(mx, my);
          const cov = smoothstep(r + 0.5, r - 0.5, dist);
          const v = Math.round(239 + (170 - 239) * cov);
          const idx = rowOff + x * 4;
          buf[idx] = v;
          buf[idx + 1] = v;
          buf[idx + 2] = v === 239 ? 237 : 170;
          buf[idx + 3] = 255;
        }
      }
      ctx.putImageData(imgData, 0, 0);
      return;
    }
    drawHalftoneDotsField(ctx, w, h, opts);
    return;
  }

  // 'school' (after-school classroom window)
  ctx.fillStyle = hasCustom ? paperCss : '#f5f3eb';
  ctx.fillRect(0, 0, w, h);
  const g = ctx.createLinearGradient(0, 0, w, h);
  g.addColorStop(0, rgbStr(paper, 0));
  g.addColorStop(0.51, rgbStr(ink, 0.13));
  g.addColorStop(0.75, rgbStr(ink, 0.06));
  g.addColorStop(1, rgbStr(ink, 0.15));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);

  // Skewed classroom window frame
  ctx.save();
  ctx.translate(w * 0.07, h * 0.08);
  const winW = w * 0.57, winH = h * 0.73;
  const skewY = -0.07 * winW;
  ctx.beginPath();
  ctx.moveTo(0, 0);
  ctx.lineTo(winW, skewY);
  ctx.lineTo(winW, winH + skewY);
  ctx.lineTo(0, winH);
  ctx.closePath();
  ctx.fillStyle = rgbStr(paper, 0.75);
  ctx.fill();
  ctx.strokeStyle = rgbStr(ink, 0.45);
  ctx.lineWidth = Math.max(1.5, Math.min(w, h) * 0.008);
  ctx.stroke();

  // Mullion grid
  ctx.lineWidth = Math.max(1, Math.min(w, h) * 0.004);
  for (const fx of [0.32, 0.64]) {
    ctx.beginPath();
    ctx.moveTo(winW * fx, skewY * fx);
    ctx.lineTo(winW * fx, winH + skewY * fx);
    ctx.stroke();
  }
  ctx.beginPath();
  ctx.moveTo(0, winH * 0.46);
  ctx.lineTo(winW, winH * 0.46 + skewY);
  ctx.stroke();
  ctx.restore();

  // Floor horizon line
  ctx.strokeStyle = rgbStr(ink, 0.35);
  ctx.lineWidth = Math.max(1, Math.min(w, h) * 0.005);
  ctx.beginPath();
  ctx.moveTo(0, h * 0.88);
  ctx.lineTo(w, h * 0.85);
  ctx.stroke();
}

// ============================================================================
// Main Dispatcher & Caching API
// ============================================================================

const PIXEL_SYNTH_MAP = {
  dot_mist: drawDotMist,
  zozo_drip: drawZozoDrip,
  suspicious_lines: drawSuspiciousLines,
  cloud_gauze: drawCloudGauze,
  uneasy_mist: drawUneasyMist,
  mottled_grad: drawMottledGrad,
  watercolor_hatch_mist: drawWatercolorHatchMist,
  marble_swirl: drawMarbleSwirl,
  black_snow: drawBlackSnow,
  kira_hatch: drawKiraHatch
};

const VECTOR_SYNTH_MAP = {
  erase_radial: drawEraseRadial,
  erase_slash: drawEraseSlash,
  erase_hatch_35: drawEraseHatch35,
  gloomy_drip: drawGloomyDrip,
  menace_hatch: drawMenaceHatch,
  eerie_lines: drawEerieLines,
  noise_splatter: drawNoiseSplatter,
  lightning_flash: drawLightningFlash,
  halftone_flash: drawHalftoneFlash,
  flash_only: drawFlashOnly
};

/**
 * Draw a preset background into an arbitrary CanvasRenderingContext2D (or SoftwareCanvas2D)
 * at rectangle (px, py, pw, ph).
 *
 * Accepts either a background type string (e.g. 'night') or a panel.background object
 * ({ type, options, transform }).
 */
export function drawPresetBackground(ctx, backgroundOrType, px, py, pw, ph) {
  const bgObj = typeof backgroundOrType === 'string'
    ? { type: backgroundOrType }
    : (backgroundOrType && typeof backgroundOrType === 'object' ? backgroundOrType : { type: 'white' });
  const type = bgObj.type ?? 'white';
  const opts = resolveBackgroundOptions(type, bgObj.options);
  const tr = bgObj.transform ?? { x: 0, y: 0, scale: 1, flip: false };
  const hasCustom = hasCustomBackgroundOptions(bgObj);
  const w = Math.max(1, Math.round(pw));
  const h = Math.max(1, Math.round(ph));

  ctx.save();
  ctx.beginPath();
  ctx.rect(px, py, pw, ph);
  ctx.clip();

  // Render onto a crisp local offscreen buffer when using pixel fields (so clip(), offset px/py, and transforms are honored)
  const usesPixelField = Boolean(PIXEL_SYNTH_MAP[type]) || type === 'tone' || type === 'noise_splatter' || type === 'halftone_flash';
  const hasTransform = Boolean(tr.flip || Math.abs(tr.x ?? 0) > 1e-4 || Math.abs(tr.y ?? 0) > 1e-4 || Math.abs((tr.scale ?? 1) - 1) > 1e-4);

  if (usesPixelField && typeof document !== 'undefined' && !ctx._isPresetOffscreen) {
    const m = ctx.getTransform?.();
    const resScale = m ? clamp(Math.max(Math.hypot(m.a, m.b), Math.hypot(m.c, m.d)), 1, 2.5) : 1;
    const bw = Math.max(1, Math.round(w * resScale));
    const bh = Math.max(1, Math.round(h * resScale));
    const off = document.createElement('canvas');
    off.width = bw;
    off.height = bh;
    const octx = off.getContext('2d');
    if (octx) {
      octx._isPresetOffscreen = true;
      drawLocalPreset(octx, type, bw, bh, opts, hasCustom);
      applyCutoutOverlay(octx, bw, bh, opts);
      drawTransformedBuffer(ctx, off, px, py, pw, ph, tr);
      ctx.restore();
      return;
    }
  }

  ctx.translate(px, py);
  if (hasTransform && !usesPixelField) {
    ctx.translate(pw * (0.5 + (tr.x ?? 0)), ph * (0.5 + (tr.y ?? 0)));
    ctx.scale((tr.flip ? -1 : 1) * (tr.scale ?? 1), tr.scale ?? 1);
    ctx.translate(-pw * 0.5, -ph * 0.5);
  }

  // SoftwareCanvas2D fallback with offset
  if (usesPixelField && (px !== 0 || py !== 0)) {
    const localSoft = createSoftwareCanvas(w, h);
    const lctx = localSoft.getContext('2d');
    drawLocalPreset(lctx, type, w, h, opts, hasCustom);
    applyCutoutOverlay(lctx, w, h, opts);
    const imgData = ctx.createImageData(w, h);
    imgData.data.set(localSoft.pixels);
    ctx.putImageData(imgData, Math.round(px), Math.round(py));
  } else {
    drawLocalPreset(ctx, type, w, h, opts, hasCustom);
    applyCutoutOverlay(ctx, w, h, opts);
  }
  ctx.restore();
}

function drawTransformedBuffer(ctx, sourceCanvas, px, py, pw, ph, tr) {
  ctx.save();
  ctx.translate(px + pw * (0.5 + (tr.x ?? 0)), py + ph * (0.5 + (tr.y ?? 0)));
  ctx.scale((tr.flip ? -1 : 1) * (tr.scale ?? 1), tr.scale ?? 1);
  ctx.drawImage(sourceCanvas, -pw * 0.5, -ph * 0.5, pw, ph);
  ctx.restore();
}

function drawLocalPreset(ctx, type, w, h, opts, hasCustom) {
  const pixFn = PIXEL_SYNTH_MAP[type];
  if (pixFn) {
    pixFn(ctx, w, h, opts);
    return;
  }
  const vecFn = VECTOR_SYNTH_MAP[type];
  if (vecFn) {
    vecFn(ctx, w, h, opts);
    return;
  }
  drawBasicPreset(ctx, type, w, h, opts, hasCustom);
}

// ============================================================================
// LRU Offscreen Cache & Thumbnail Generator for Smooth UI Rendering
// ============================================================================

const PRESET_CACHE = new Map();
const MAX_PRESET_CACHE = 80;
const THUMB_CACHE = new Map();
const MAX_THUMB_CACHE = 120;

function presetCacheKey(bgObj, w, h) {
  const type = bgObj?.type ?? 'white';
  const opts = resolveBackgroundOptions(type, bgObj?.options);
  const tr = bgObj?.transform ?? { x: 0, y: 0, scale: 1, flip: false };
  return JSON.stringify([
    type,
    Math.round(opts.density * 100),
    Math.round(opts.scale * 100),
    Math.round(opts.angle),
    opts.invert ? 1 : 0,
    opts.palette,
    Math.round(opts.center.x * 100),
    Math.round(opts.center.y * 100),
    opts.cutout,
    Math.round(opts.cutout_radius * 100),
    Math.round(opts.cutout_scale * 100),
    opts.seed,
    Math.round((tr.x ?? 0) * 100),
    Math.round((tr.y ?? 0) * 100),
    Math.round((tr.scale ?? 1) * 100),
    tr.flip ? 1 : 0,
    w,
    h
  ]);
}

function setLru(map, key, val, limit) {
  if (map.has(key)) map.delete(key);
  map.set(key, val);
  if (map.size > limit) {
    const first = map.keys().next().value;
    map.delete(first);
  }
}

/**
 * Render a preset background onto a target HTMLCanvasElement using an LRU cache
 * so repeated UI re-renders (typing, dragging balloons) remain instantaneous.
 */
export function renderPresetToCanvasElement(canvas, background, targetW, targetH) {
  const ctx = canvas?.getContext?.('2d');
  if (!ctx || typeof document === 'undefined') return false;
  const w = clamp(Math.round(targetW || 420), 64, 960);
  const h = clamp(Math.round(targetH || 420), 64, 960);
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;

  const key = presetCacheKey(background, w, h);
  let cached = PRESET_CACHE.get(key);
  if (!cached) {
    cached = document.createElement('canvas');
    cached.width = w;
    cached.height = h;
    const cctx = cached.getContext('2d');
    if (!cctx) return false;
    cctx._isPresetOffscreen = true;
    drawPresetBackground(cctx, background, 0, 0, w, h);
    setLru(PRESET_CACHE, key, cached, MAX_PRESET_CACHE);
  } else {
    // refresh LRU position
    PRESET_CACHE.delete(key);
    PRESET_CACHE.set(key, cached);
  }

  ctx.clearRect(0, 0, w, h);
  ctx.drawImage(cached, 0, 0, w, h);
  return true;
}

/**
 * Generate and cache a thumbnail data URL for the Studio background picker UI.
 */
export function getPresetThumbnailDataURL(type, optionsOverride = null, width = 92, height = 66) {
  if (typeof document === 'undefined') return '';
  const bgObj = optionsOverride ? { type, options: optionsOverride } : { type };
  const key = presetCacheKey(bgObj, width, height);
  const hit = THUMB_CACHE.get(key);
  if (hit) return hit;

  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (!ctx || typeof canvas.toDataURL !== 'function') return '';
  ctx._isPresetOffscreen = true;
  drawPresetBackground(ctx, bgObj, 0, 0, width, height);
  const url = canvas.toDataURL('image/png');
  setLru(THUMB_CACHE, key, url, MAX_THUMB_CACHE);
  return url;
}

/**
 * Pure Node.js / Software RGBA renderer returning { width, height, pixels: Uint8ClampedArray }.
 * Requires zero browser or DOM APIs.
 */
export function renderBackgroundToRGBA(background, width = 800, height = 480) {
  const w = Math.max(1, Math.round(width));
  const h = Math.max(1, Math.round(height));
  const soft = createSoftwareCanvas(w, h);
  const ctx = soft.getContext('2d');
  drawPresetBackground(ctx, background, 0, 0, w, h);
  return { width: w, height: h, pixels: soft.pixels };
}

/**
 * Draw only the cutout/flash overlay onto a CanvasRenderingContext2D (e.g. over an image background).
 */
export function drawCutoutOverlay(ctx, backgroundOrOptions, px, py, pw, ph) {
  const rawOpts = backgroundOrOptions?.options ?? backgroundOrOptions ?? {};
  const type = backgroundOrOptions?.type ?? 'white';
  const opts = resolveBackgroundOptions(isPresetBackgroundType(type) ? type : 'white', rawOpts);
  if (!opts.cutout || opts.cutout === 'none') return;
  const w = Math.max(1, Math.round(pw));
  const h = Math.max(1, Math.round(ph));
  ctx.save();
  ctx.beginPath();
  ctx.rect(px, py, pw, ph);
  ctx.clip();
  ctx.translate(px, py);
  applyCutoutOverlay(ctx, w, h, opts);
  ctx.restore();
}

/**
 * Render only the transparent cutout/flash overlay onto a target HTMLCanvasElement.
 */
export function renderCutoutToCanvasElement(canvas, background, targetW, targetH) {
  const ctx = canvas?.getContext?.('2d');
  if (!ctx || typeof document === 'undefined') return false;
  const w = clamp(Math.round(targetW || 420), 64, 960);
  const h = clamp(Math.round(targetH || 420), 64, 960);
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  ctx.clearRect(0, 0, w, h);
  drawCutoutOverlay(ctx, background, 0, 0, w, h);
  return true;
}
