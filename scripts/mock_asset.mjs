import { writeFile } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';
import { demoCut, encodePNG } from '../server/png.mjs';
import { isPresetBackgroundType, renderBackgroundToRGBA } from '../shared/background-presets.mjs';

let source=''; for await(const part of process.stdin) source+=part;
const panel=JSON.parse(source), [file, stage]=process.argv.slice(2);

if(stage==='background') {
  const w=800,h=480;
  let pixels;
  if(isPresetBackgroundType(panel.background?.type)) {
    pixels=renderBackgroundToRGBA(panel.background,w,h).pixels;
  } else {
    pixels=new Uint8Array(w*h*4);
    for(let i=0;i<w*h;i++)pixels.set([245,245,245,255],i*4);
  }
  await writeFile(file,encodePNG(w,h,pixels));
  console.log(JSON.stringify({file:'/assets/'+basename(file),width:w,height:h}));
} else if(stage==='bg_shot') {
  // 3DGS mock shot: 800x480 RGB rendering with depth
  const w=800, h=480, pixels=new Uint8Array(w*h*4);
  const cam = panel.background?.scene?.camera;
  const yaw = cam?.rotation ? Math.round(cam.rotation[1] * 100) : 0;
  for(let y=0;y<h;y++) for(let x=0;x<w;x++) {
    // 擬似的な透視パースグリッド（カメラのyawやposでシフト）
    const cx = x - w/2 - yaw;
    const cy = y - h/2;
    const grid = (Math.abs(cx) % 40 < 2 || Math.abs(cy) % 40 < 2) ? 180 : 240;
    pixels.set([grid, grid, grid, 255], (y*w+x)*4);
  }
  const depthFile = join(dirname(file), basename(file, '.png') + '_depth.png');
  const depthPixels = new Uint8Array(w*h*4);
  for(let i=0; i<w*h; i++) {
    const d = Math.min(255, Math.floor(i / (w*h) * 255));
    depthPixels.set([d, d, d, 255], i*4);
  }
  await writeFile(file, encodePNG(w, h, pixels));
  await writeFile(depthFile, encodePNG(w, h, depthPixels));
  console.log(JSON.stringify({
    file: '/assets/' + basename(file),
    depth_file: '/assets/' + basename(depthFile),
    width: w,
    height: h
  }));
} else if(stage==='bg_style') {
  // 漫画調スタイライズ mock: 4階調減色 + 輪郭
  const w=800, h=480, pixels=new Uint8Array(w*h*4);
  const seed = panel.background?.scene?.style?.seed ?? 42;
  for(let y=0;y<h;y++) for(let x=0;x<w;x++) {
    const val = (Math.sin(x / 30) * Math.cos(y / 30) * 128 + 128 + (seed % 10)) % 256;
    let tone = 255;
    if (val < 64) tone = 30;
    else if (val < 128) tone = 120;
    else if (val < 192) tone = 200;
    pixels.set([tone, tone, tone, 255], (y*w+x)*4);
  }
  await writeFile(file, encodePNG(w, h, pixels));
  console.log(JSON.stringify({file:'/assets/'+basename(file), width:w, height:h}));
} else {
  const cut=demoCut(panel,stage),maskFile=join(dirname(file),basename(file,'.png')+'_mask.png');
  await writeFile(file,cut.image);await writeFile(maskFile,cut.mask);
  console.log(JSON.stringify({file:'/assets/'+basename(file),mask:'/assets/'+basename(maskFile),width:cut.width,height:cut.height}));
}
