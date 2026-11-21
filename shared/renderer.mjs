import { computePanelGeometry } from './panel-geometry.mjs';
import { panelRect, panelLayers, staticEffect } from './model.mjs';
import { balloonPaddingRatio, buildBalloonGeometry, computeBalloonStrokeWidth, normalizeBalloonShape, populateBalloonSVG, resolveTailStyle } from './balloon-svg.mjs';
import { mergeCompositePreviewLayers } from './reference-assets.mjs';
import {
  drawCutoutOverlay,
  drawPresetBackground,
  getBackgroundPresetMeta,
  hasCustomBackgroundOptions,
  isPresetBackgroundType,
  LEGACY_BASIC_BACKGROUND_TYPES,
  presetUsesCenterHandle,
  renderCutoutToCanvasElement,
  renderPresetToCanvasElement,
  resolveBackgroundOptions
} from './background-presets.mjs';

const NS='http://www.w3.org/2000/svg';
let hitCanvas=null,hitCtx=null;
export function isPixelTransparent(img,clientX,clientY){
  if(typeof document==='undefined'||!img||img.tagName!=='IMG'||!img.naturalWidth||!img.naturalHeight)return false;
  const rect=img.getBoundingClientRect();
  if(rect.width<=0||rect.height<=0)return false;
  const relX=(clientX-rect.left)/rect.width,relY=(clientY-rect.top)/rect.height;
  if(relX<0||relX>1||relY<0||relY>1)return true;
  if(!hitCanvas){hitCanvas=document.createElement('canvas');hitCtx=hitCanvas.getContext('2d',{willReadFrequently:true});}
  if(!hitCtx)return false;
  const px=Math.floor(relX*img.naturalWidth),py=Math.floor(relY*img.naturalHeight);
  hitCanvas.width=1;hitCanvas.height=1;
  hitCtx.clearRect(0,0,1,1);
  try{
    hitCtx.drawImage(img,px,py,1,1,0,0,1,1);
    const pixel=hitCtx.getImageData(0,0,1,1).data;
    return pixel[3]<15;
  }catch{return false;}
}
const node=(tag,className)=>{const el=document.createElement(tag);if(className)el.className=className;return el;};
function svgNode(tag,attrs){const el=document.createElementNS(NS,tag);for(const [k,v]of Object.entries(attrs))el.setAttribute(k,v);return el;}
export function dialogueText(master,dialogue,locale='ja') {
  return locale==='ja'?dialogue.text:(master.locales?.[locale]?.[dialogue.id]??dialogue.text);
}
const VERTICAL={'、':'︑','。':'︒','「':'﹁','」':'﹂','『':'﹃','』':'﹄','（':'︵','）':'︶','…':'︙','―':'︱','—':'︱'};
const FORBIDDEN_START=new Set([...('、。，．！？?!」』）】〕〉》ぁぃぅぇぉっゃゅょァィゥェォッャュョー…')]);
const FORBIDDEN_END=new Set([...('「『（【〔〈《')]);
export function textTokens(text) {
  const tokens=[];const pattern=/[｜|]([^《\n]+)《([^》\n]+)》/g;let start=0;
  const split=(part)=>Array.from(new Intl.Segmenter('ja',{granularity:'grapheme'}).segment(part),s=>({text:s.segment}));
  for(const match of text.matchAll(pattern)){tokens.push(...split(text.slice(start,match.index)));tokens.push({text:match[1],ruby:match[2]});start=match.index+match[0].length;}
  tokens.push(...split(text.slice(start)));return tokens;
}
export function verticalColumns(tokens,capacity) {
  const columns=[];let col=[];
  const length=(a)=>a.reduce((n,t)=>n+[...t.text].length,0);
  for(const token of tokens) {
    if(token.text==='\n'){columns.push(col);col=[];continue;}
    if(col.length&&length(col)+[...token.text].length>capacity) {
      if(FORBIDDEN_START.has(token.text)){col.push(token);columns.push(col);col=[];continue;}
      let carry=[];
      if(FORBIDDEN_END.has(col.at(-1).text))carry=[col.pop()];
      columns.push(col);col=[...carry];
    }
    col.push(token);
  }
  if(col.length)columns.push(col);return columns;
}
function horizontalLines(ctx,text,width) {
  const lines=[];
  for(const paragraph of text.split('\n')) {
    let line='';const units=paragraph.match(/\S+\s*|\s+/g)??[''];
    for(const unit of units) {
      if(ctx.measureText(line+unit).width<=width){line+=unit;continue;}
      if(line){lines.push(line.trim());line='';}
      for(const char of unit) {
        if(line&&ctx.measureText(line+char).width>width){lines.push(line.trim());line='';}
        line+=char;
      }
    }
    lines.push(line.trim());
  }
  return lines;
}
export function drawDialogue(canvas,text,style,direction='vertical',opts={}) {
  const rect=opts.width>0&&opts.height>0?{width:opts.width,height:opts.height}:canvas.getBoundingClientRect();if(rect.width<1||rect.height<1)return;
  const ratio=opts.ratio>0?opts.ratio:Math.min(devicePixelRatio||1,3);
  canvas.width=Math.ceil(rect.width*ratio);canvas.height=Math.ceil(rect.height*ratio);
  const ctx=canvas.getContext('2d');ctx.scale(ratio,ratio);ctx.fillStyle='#1e2023';ctx.textAlign='center';ctx.textBaseline='middle';
  const W=rect.width,H=rect.height,padRatio=opts.paddingRatio??.12;
  const padX=W*padRatio,padY=H*padRatio;
  const availW=Math.max(7,W-padX*2),availH=Math.max(7,H-padY*2);
  const halo=Boolean(opts.halo);
  const weight=Number.isFinite(Number(style.font_weight))?Math.round(Number(style.font_weight)):400;
  const extraBoldWidth=weight>700?((weight-700)/200)*0.035:0;
  const paintText=(value,tx,ty,scale=1)=>{
    if(halo&&typeof ctx.strokeText==='function'){ctx.strokeStyle='rgba(255,254,250,.94)';ctx.lineWidth=Math.max(2,size*scale*.24);ctx.lineJoin='round';ctx.strokeText(value,tx,ty);}
    if(extraBoldWidth>0&&typeof ctx.strokeText==='function'){ctx.strokeStyle='#1e2023';ctx.lineWidth=Math.max(.4,size*scale*extraBoldWidth);ctx.lineJoin='round';ctx.strokeText(value,tx,ty);}
    ctx.fillText(value,tx,ty);
  };
  const tokens=textTokens(text);
  const targetFontSize=Number.isFinite(Number(style.font_size))?Number(style.font_size):16;
  let size=Math.min(targetFontSize,Math.ceil(Math.max(availW,availH)*2)/2),columns,lines;
  const family=style.font_family==='sans-serif'?'"Yu Gothic", "Noto Sans CJK JP", sans-serif':'"Yu Mincho", "Noto Serif CJK JP", serif';
  for(;size>=7;size-=.5) {
    ctx.font=`${weight} ${size}px ${family}`;
    if(direction==='vertical') {
      columns=verticalColumns(tokens,Math.max(1,Math.floor(availH/size)));
      const maxColLen=Math.max(0,...columns.map(col=>col.reduce((n,t)=>n+[...t.text].length,0)));
      if(maxColLen*size<=availH&&columns.length*size*style.line_height<=availW)break;
    } else {
      lines=horizontalLines(ctx,tokens.map(t=>t.text).join(''),availW);
      const maxLineW=Math.max(0,...lines.map(line=>ctx.measureText(line).width));
      if(maxLineW<=availW&&lines.length*size*style.line_height<=availH)break;
    }
  }
  size=Math.max(7,size);ctx.font=`${weight} ${size}px ${family}`;
  if(direction==='vertical') {
    columns=verticalColumns(tokens,Math.max(1,Math.floor(availH/size)));
    let x=W/2+(columns.length-1)*size*style.line_height/2;
    for(const col of columns) {
      let y=H/2-col.reduce((n,t)=>n+[...t.text].length,0)*size/2+size/2;
      for(const token of col) {
        const tokenStart=y;
        for(const char of token.text) {
          ctx.save();ctx.translate(x,y);
          if(char==='ー'||/^[A-Za-z0-9\-!?]$/.test(char)){ctx.rotate(Math.PI/2);paintText(char,0,0);}
          else paintText(VERTICAL[char]??char,0,0);
          ctx.restore();y+=size;
        }
        if(token.ruby) {
          ctx.save();ctx.font=`${weight} ${size*.42}px ${family}`;
          const span=[...token.text].length*size,step=Math.min(size*.5,span/[...token.ruby].length);
          let ry=tokenStart-size/2+(span-step*([...token.ruby].length-1))/2;
          for(const ruby of token.ruby){paintText(VERTICAL[ruby]??ruby,x+size*.68,ry,.42);ry+=step;}
          ctx.restore();
        }
      }
      x-=size*style.line_height;
    }
  } else {
    lines=horizontalLines(ctx,tokens.map(t=>t.text).join(''),availW);
    const start=H/2-(lines.length-1)*size*style.line_height/2;
    lines.forEach((line,i)=>paintText(line,W/2,start+i*size*style.line_height));
  }
  canvas.dataset.fontSize=size;
  canvas.dataset.fontWeight=weight;
}
function renderBalloonShapeSVG(svg,dialogue,logicalW,logicalH,strokeLogical) {
  const box=dialogue.balloon;
  const tailStyle=resolveTailStyle(box);
  const tail=tailStyle!=='none'&&box.tail
    ? {style:tailStyle,tip:{x:((box.tail.x-box.x)/Math.max(box.w,.01))*logicalW,y:((box.tail.y-box.y)/Math.max(box.h,.01))*logicalH}}
    : null;
  const geometry=buildBalloonGeometry({shape:box.shape,width:logicalW,height:logicalH,tail,strokeWidth:strokeLogical});
  populateBalloonSVG(svg,geometry);
  svg.dataset.balloonShape=normalizeBalloonShape(box.shape);
  svg.dataset.tailStyle=tailStyle;
  return svg;
}
function effectsSVG(effects) {
  const svg=svgNode('svg',{viewBox:'0 0 800 500',preserveAspectRatio:'none','aria-hidden':'true'});
  const list=typeof effects==='string'?[{preset:effects}]:effects??[];
  for(const effect of list) {
    const type=effect.preset,intensity=effect.intensity??.5,cx=(effect.center?.x??.5)*800,cy=(effect.center?.y??.5)*500;
    if(type==='speed')for(let i=0;i<35;i++)svg.append(svgNode('line',{x1:0,y1:i*15,x2:800,y2:i*15-110,stroke:'#252525','stroke-width':i%4===0?2:0.5,opacity:.08+intensity*.35}));
    if(type==='focus')for(let i=0;i<90;i++){const a=i*Math.PI/45;svg.append(svgNode('line',{x1:cx+Math.cos(a)*260,y1:cy+Math.sin(a)*150,x2:cx+Math.cos(a)*800,y2:cy+Math.sin(a)*700,stroke:'#252525','stroke-width':i%3===0?2:0.7,opacity:.12+intensity*.5}));}
  }
  return svg;
}
const BBOX_HANDLES=[
  {dir:'nw',x:0,y:0,kind:'corner',angle:-45,label:'左上を拡大縮小'},
  {dir:'n',x:.5,y:0,kind:'edge-h',angle:0,label:'上辺を調整'},
  {dir:'ne',x:1,y:0,kind:'corner',angle:45,label:'右上を拡大縮小'},
  {dir:'e',x:1,y:.5,kind:'edge-v',angle:90,label:'右辺を調整'},
  {dir:'se',x:1,y:1,kind:'corner',angle:135,label:'右下を拡大縮小'},
  {dir:'s',x:.5,y:1,kind:'edge-h',angle:180,label:'下辺を調整'},
  {dir:'sw',x:0,y:1,kind:'corner',angle:225,label:'左下を拡大縮小'},
  {dir:'w',x:0,y:.5,kind:'edge-v',angle:270,label:'左辺を調整'}
];
function resizeCursor(baseAngle,rotation=0) {
  const deg=(((baseAngle+rotation)%180)+180)%180;
  const sector=Math.round(deg/45)%4;
  return ['ns-resize','nesw-resize','ew-resize','nwse-resize'][sector];
}
/**
 * Compute an updated normalized {x, y, w, h} bounding box from a handle drag.
 * Projects screen pixel deltas into the element's rotated local frame so rotated
 * elements resize cleanly along their visual axes and anchor opposite edges.
 */
export function computeResizedBox(start,dir,deltaPx,parentSize,opts={}) {
  const pw=Math.max(1,Number(parentSize?.width)||1),ph=Math.max(1,Number(parentSize?.height)||1);
  const rotation=Number(opts.rotation)||0;
  const minSize=opts.minSize??.03,maxSize=opts.maxSize??2,minPos=opts.minPos??-2,maxPos=opts.maxPos??2;
  const centered=Boolean(opts.centered);
  const hasW=dir.includes('w'),hasE=dir.includes('e'),hasN=dir.includes('n'),hasS=dir.includes('s');
  const keepAspect=Boolean(opts.keepAspect)&&(hasW||hasE)&&(hasN||hasS);
  const startW=start.w*pw,startH=start.h*ph;
  const startCx=(start.x+start.w/2)*pw,startCy=(start.y+start.h/2)*ph;
  const minWPx=Math.min(minSize*pw,startW),maxWPx=Math.max(maxSize*pw,startW);
  const minHPx=Math.min(minSize*ph,startH),maxHPx=Math.max(maxSize*ph,startH);
  const rad=(rotation*Math.PI)/180,cos=Math.cos(rad),sin=Math.sin(rad);
  const dx=Number(deltaPx?.dx)||0,dy=Number(deltaPx?.dy)||0;
  const ldx=dx*cos+dy*sin,ldy=-dx*sin+dy*cos,factor=centered?2:1;
  let newW=startW+(hasE?ldx*factor:hasW?-ldx*factor:0);
  let newH=startH+(hasS?ldy*factor:hasN?-ldy*factor:0);
  newW=Math.max(minWPx,Math.min(maxWPx,newW));
  newH=Math.max(minHPx,Math.min(maxHPx,newH));
  if(keepAspect&&startW>0&&startH>0){
    const scaleW=newW/startW,scaleH=newH/startH;
    let scale=Math.abs(scaleW-1)>=Math.abs(scaleH-1)?scaleW:scaleH;
    const minScale=Math.max(minWPx/startW,minHPx/startH),maxScale=Math.min(maxWPx/startW,maxHPx/startH);
    scale=Math.max(minScale,Math.min(maxScale,scale));
    newW=startW*scale;newH=startH*scale;
  }
  const round3=v=>Math.round(v*1000)/1000;
  const clampPos=v=>Math.max(minPos,Math.min(maxPos,v));
  const clampW=v=>Math.max(Math.min(minSize,start.w),Math.min(Math.max(maxSize,start.w),v));
  const clampH=v=>Math.max(Math.min(minSize,start.h),Math.min(Math.max(maxSize,start.h),v));
  if(Math.abs(rotation)<1e-6&&!centered){
    let x=start.x,y=start.y;
    let w=hasW||hasE?clampW(round3(newW/pw)):start.w;
    let h=hasN||hasS?clampH(round3(newH/ph)):start.h;
    if(hasW){
      const anchorR=start.x+start.w;
      x=round3(anchorR-w);
      if(x<minPos){x=minPos;w=clampW(round3(anchorR-x));}
      else if(x>maxPos){x=maxPos;}
    }else if(hasE){
      x=clampPos(start.x);
    }
    if(hasN){
      const anchorB=start.y+start.h;
      y=round3(anchorB-h);
      if(y<minPos){y=minPos;h=clampH(round3(anchorB-y));}
      else if(y>maxPos){y=maxPos;}
    }else if(hasS){
      y=clampPos(start.y);
    }
    return {x,y,w,h};
  }
  const localShiftX=centered?0:(hasE?(newW-startW)/2:hasW?-(newW-startW)/2:0);
  const localShiftY=centered?0:(hasS?(newH-startH)/2:hasN?-(newH-startH)/2:0);
  const worldShiftX=localShiftX*cos-localShiftY*sin,worldShiftY=localShiftX*sin+localShiftY*cos;
  const newCx=startCx+worldShiftX,newCy=startCy+worldShiftY;
  return {
    x:clampPos(round3((newCx-newW/2)/pw)),
    y:clampPos(round3((newCy-newH/2)/ph)),
    w:clampW(round3(newW/pw)),
    h:clampH(round3(newH/ph))
  };
}
function applyBoxStyle(el,box) {
  el.style.left=`${box.x*100}%`;
  el.style.top=`${box.y*100}%`;
  el.style.width=`${box.w*100}%`;
  el.style.height=`${box.h*100}%`;
}
/** Attach 8-point bounding-box resize handles to an editable balloon or SFX box. */
function attachResizeHandles(el,parent,getStart,opts={}) {
  const rotation=Number(opts.rotation)||0;
  for(const spec of BBOX_HANDLES){
    const btn=node('button',`bbox-handle bbox-handle-${spec.dir} bbox-kind-${spec.kind}`);
    btn.type='button';
    btn.title=spec.label;
    btn.setAttribute('aria-label',spec.label);
    btn.dataset.bboxHandle=spec.dir;
    btn.style.left=`${spec.x*100}%`;
    btn.style.top=`${spec.y*100}%`;
    btn.style.cursor=resizeCursor(spec.angle,rotation);
    btn.addEventListener('click',e=>e.stopPropagation());
    btn.addEventListener('pointerdown',event=>{
      if(event.button!==0)return;
      event.stopPropagation();event.preventDefault();
      btn.setPointerCapture?.(event.pointerId);
      const rect=parent.getBoundingClientRect(),start=getStart(),ox=event.clientX,oy=event.clientY;
      let moved=false,latest={...start};
      const move=e=>{
        const dx=e.clientX-ox,dy=e.clientY-oy;
        if(!moved&&Math.hypot(dx,dy)>2){moved=true;el.classList.add('resizing');opts.onDragState?.(true);}
        if(!moved)return;
        latest=computeResizedBox(start,spec.dir,{dx,dy},rect,{rotation,keepAspect:e.shiftKey,centered:e.altKey});
        applyBoxStyle(el,latest);
        opts.onPreview?.(latest);
      };
      const cleanup=()=>{
        btn.removeEventListener('pointermove',move);btn.removeEventListener('pointerup',end);btn.removeEventListener('pointercancel',cancel);
      };
      const end=()=>{
        cleanup();
        if(!moved)return;
        if(typeof window!=='undefined'){
          const suppressClick=evt=>{evt.stopPropagation();evt.preventDefault();};
          window.addEventListener('click',suppressClick,true);
          setTimeout(()=>window.removeEventListener('click',suppressClick,true),80);
        }
        el.classList.remove('resizing');
        opts.onDragState?.(false);
        opts.onCommit?.(latest);
      };
      const cancel=()=>{
        cleanup();
        if(!moved)return;
        el.classList.remove('resizing');
        opts.onDragState?.(false);
        applyBoxStyle(el,start);
        opts.onPreview?.(start);
      };
      btn.addEventListener('pointermove',move);btn.addEventListener('pointerup',end);btn.addEventListener('pointercancel',cancel);
    });
    el.append(btn);
  }
}
function draggable(el,parent,start,onMove,applyStyle,onDragState) {
  el.addEventListener('pointerdown',event=>{
    if(event.button!==0)return;
    if(el.tagName==='IMG'&&isPixelTransparent(el,event.clientX,event.clientY)){
      el.style.pointerEvents='none';
      const under=document.elementFromPoint(event.clientX,event.clientY);
      el.style.pointerEvents='';
      if(under&&under!==el){
        under.dispatchEvent(new PointerEvent('pointerdown',event));
      }
      return;
    }
    event.stopPropagation();el.setPointerCapture(event.pointerId);
    const rect=parent.getBoundingClientRect(),ox=event.clientX,oy=event.clientY;
    let moved=false;
    let value={...start};
    const update=v=>{
      if(applyStyle)applyStyle(el,v);
      else{el.style.left=`${v.x*100}%`;el.style.top=`${v.y*100}%`;}
    };
    const move=e=>{
      if(!moved&&Math.hypot(e.clientX-ox,e.clientY-oy)>3){moved=true;onDragState?.(true);}
      if(!moved)return;
      value={x:start.x+(e.clientX-ox)/rect.width,y:start.y+(e.clientY-oy)/rect.height};
      update(value);
    };
    const end=e=>{
      el.removeEventListener('pointermove',move);el.removeEventListener('pointerup',end);el.removeEventListener('pointercancel',cancel);
      if(moved){
        if(typeof window!=='undefined'){
          const suppressClick=evt=>{evt.stopPropagation();evt.preventDefault();};
          window.addEventListener('click',suppressClick,true);
          setTimeout(()=>window.removeEventListener('click',suppressClick,true),80);
        }
        onDragState?.(false);
        onMove(value, e);
      }
    };
    const cancel=()=>{
      el.removeEventListener('pointermove',move);el.removeEventListener('pointerup',end);el.removeEventListener('pointercancel',cancel);
      if(moved)onDragState?.(false);
      update(start);
    };
    el.addEventListener('pointermove',move);el.addEventListener('pointerup',end);el.addEventListener('pointercancel',cancel);
  });
}
export function renderPage(container,master,page,manifest,options={}) {
  const section=node('section','manga-page');section.setAttribute('aria-label',`ページ ${master.pages.indexOf(page)+1}`);section.style.aspectRatio=`${master.page_size.width} / ${master.page_size.height}`;
  section.dataset.pageId=page.id;
  const {width,height}=master.page_size;
  const bleeds = Object.fromEntries(page.panels.filter(p=>p.bleed).map(p=>[p.id, p.bleed]));
  const geomOptions = (page.trim || Object.keys(bleeds).length > 0) ? { trim: page.trim, bleed_mm: page.bleed_mm, bleeds } : {};
  const geometry=page.composition===undefined?null:computePanelGeometry(page.composition,master.page_size,page.panels.map(panel=>panel.id),undefined,geomOptions);
  const transcript=geometry?node('div','composition-transcript'):null;
  if(geometry)section.classList.add('manga-composition');
  const canvases=[],balloonEntries=[],sfxEntries=[];
  const refreshBalloonPreview=(entry,nextBox,redrawText=false)=>{
    entry.previewBox=nextBox;
    const previewDialogue={...entry.dialogue,balloon:{...entry.dialogue.balloon,...nextBox}};
    const actualW=Math.max(12,nextBox.w*entry.panelW),actualH=Math.max(12,nextBox.h*entry.panelH);
    entry.curW=actualW;entry.curH=actualH;
    renderBalloonShapeSVG(entry.shapeNode,previewDialogue,actualW,actualH,entry.strokeLogical);
    if(redrawText&&entry.canvasArgs)drawDialogue(...entry.canvasArgs);
  };
  const dialogueLayer=node('div','manga-dialogue-layer');
  dialogueLayer.style.zIndex='50';
  const activeItem=options.activeItem??null,onSelectElement=options.onSelectElement??null;
  for(const panel of page.panels) {
    const shape=geometry?.get(panel.id);
    const bounds=shape?.bounds;
    const rect=bounds?{x:bounds.x/width,y:bounds.y/height,w:bounds.w/width,h:bounds.h/height}:panelRect(page,panel);if(!rect)continue;
    const figure=node('figure','manga-panel');figure.dataset.panelId=panel.id;figure.classList.toggle('selected',panel.id===options.selected);figure.classList.toggle('active-scope',activeItem?.type==='panel'&&activeItem?.panelId===panel.id);
    figure.style.cssText=`left:${rect.x*100}%;top:${rect.y*100}%;width:${rect.w*100}%;height:${rect.h*100}%;`;
    if(options.onSelect){
      figure.tabIndex=0;
      figure.addEventListener('click',e=>{
        if(e.target===figure||(figure.contains(e.target)&&!e.target.closest('[data-layer],[data-dialogue-id],[data-sfx-id],button'))){
          if(onSelectElement)onSelectElement({type:'panel',id:panel.id,panelId:panel.id},e);
          else options.onSelect(panel.id);
        }
      });
      figure.addEventListener('keydown',e=>{if(e.key==='Enter')options.onSelect(panel.id);});
    }
    const stages=manifest?.panels?.[panel.id]?.stages??{};figure.dataset.motionCamera='true';
    const composite=panel.background.composite===true;
    const bgTransform=panel.background.transform??{x:0,y:0,scale:1,flip:false,z:0};
    const isBgActive=activeItem?.type==='background'&&activeItem?.panelId===panel.id;
    const background=node('div',`panel-background bg-${panel.background.type}${composite?' panel-composite':''}${isBgActive?' active-scope':''}`);background.dataset.layer='background';
    background.dataset.layerId='background';
    if(bgTransform.z!==undefined&&bgTransform.z!==0)background.style.zIndex=bgTransform.z;
    if(onSelectElement){
      background.addEventListener('click',e=>{
        if(background.contains(e.target)){
          e.stopPropagation();
          onSelectElement({type:'background',id:'background',panelId:panel.id},e);
        }
      });
    }
    if(options.nameMode) {
      background.className=`panel-background name-background${isBgActive?' active-scope':''}`;
      const label=node('span');
      label.className='name-background-label';
      const bgMeta=getBackgroundPresetMeta(panel.background.type);
      label.textContent=`背景 · ${bgMeta?bgMeta.label:panel.background.type}`;
      if(onSelectElement){
        label.style.cursor='pointer';
        label.title='背景を編集';
        label.addEventListener('click',e=>{
          e.stopPropagation();
          onSelectElement({type:'background',id:'background',panelId:panel.id,fromHandle:true},e);
        });
      }
      const direction=node('p');
      direction.textContent=panel.direction;
      background.append(label);
      const enabledRefs=(panel.reference_assets??[]).filter(r=>r&&r.enabled===true);
      if(enabledRefs.length){
        const refBadge=node('span','name-ref-badge');
        refBadge.textContent=`参照 ${enabledRefs.length}件`;
        refBadge.title=enabledRefs.map(r=>`${r.origin}:${r.purpose}`).join(', ');
        background.append(refBadge);
      }
      if(options.showNameDirections)background.append(direction);
      if(options.showNameComposite!==false){
        const previewLayers=mergeCompositePreviewLayers(panel,{includeAdopted:true});
        if(previewLayers.length){
          const compBox=node('div','name-composite-preview');
          compBox.dataset.layer='character';
          compBox.style.position='absolute';
          compBox.style.inset='0';
          compBox.style.pointerEvents='none';
          compBox.style.zIndex='1';
          for(const item of previewLayers){
            const ov=node('img',`name-composite-layer kind-${item.kind}`);
            ov.src=item.src;
            ov.alt='';
            ov.draggable=false;
            ov.style.position='absolute';
            ov.style.pointerEvents='none';
            ov.style.opacity=String(item.opacity);
            if(item.frameAligned||!item.transform){
              ov.style.left='0';
              ov.style.top='0';
              ov.style.width='100%';
              ov.style.height='100%';
              ov.style.objectFit='contain';
              if(item.transform?.flip)ov.style.transform='scaleX(-1)';
            }else{
              ov.style.left=`${(item.transform.x??.5)*100}%`;
              ov.style.top=`${(item.transform.y??0)*100}%`;
              ov.style.width=`${(item.transform.scale??1)*46}%`;
              ov.style.transform=`translateX(-50%) scaleX(${item.transform.flip?-1:1})`;
            }
            compBox.append(ov);
          }
          background.append(compBox);
        }
      }
    } else if(panel.background.type==='image'||panel.background.type==='scene3d') {
      const bgSrc=panel.background.file??(composite?'':stages.background?.file)??'';
      if(bgSrc){
        const img=node('img');img.src=bgSrc;img.alt='';img.draggable=false;
        img.style.position='absolute';
        img.style.left=`calc(50% + ${bgTransform.x*100}%)`;
        img.style.top=`calc(50% + ${bgTransform.y*100}%)`;
        img.style.width=`${bgTransform.scale*100}%`;
        img.style.height=`${bgTransform.scale*100}%`;
        img.style.transform=`translate(-50%, -50%) scaleX(${bgTransform.flip?-1:1})`;
        img.style.objectFit='contain';
        if(options.onBackgroundMove) {
          img.style.cursor='grab';
          const centerGuide=node('div','panel-center-guide');
          centerGuide.dataset.layer='background';
          centerGuide.setAttribute('aria-hidden','true');
          figure.append(centerGuide);

          const pivotIndicator=node('button',`bg-pivot-indicator${isBgActive?' active-scope':''}`);
          pivotIndicator.type='button';
          pivotIndicator.title='コマ画像中心（ピボット）をドラッグして配置';
          pivotIndicator.dataset.layer='background';
          pivotIndicator.style.left=`calc(50% + ${bgTransform.x*100}%)`;
          pivotIndicator.style.top=`calc(50% + ${bgTransform.y*100}%)`;
          if(bgTransform.z!==undefined&&bgTransform.z>=8)pivotIndicator.style.zIndex=bgTransform.z+1;
          const pivotSvg=svgNode('svg',{viewBox:'0 0 24 24',class:'pivot-icon','aria-hidden':'true'});
          pivotSvg.append(
            svgNode('path',{d:'M12 2v20M2 12h20M9 4.5L12 2l3 2.5M9 19.5L12 22l3-2.5M4.5 9L2 12l2.5 3M19.5 9L22 12l-2.5 3',stroke:'#fff','stroke-width':1.8,'stroke-linecap':'round','stroke-linejoin':'round',fill:'none'}),
            svgNode('circle',{cx:12,cy:12,r:2.2,fill:'#fff'})
          );
          pivotIndicator.append(pivotSvg);

          const clampBg=v=>({x:Math.max(-2,Math.min(2,v.x)),y:Math.max(-2,Math.min(2,v.y))});
          const applyBgPosition=(target,pos)=>{
            const clamped=clampBg(pos);
            const l=`calc(50% + ${clamped.x*100}%)`,t=`calc(50% + ${clamped.y*100}%)`;
            img.style.left=l;
            img.style.top=t;
            pivotIndicator.style.left=l;
            pivotIndicator.style.top=t;
          };
          const setDragging=active=>{
            img.style.cursor=active?'grabbing':'grab';
            pivotIndicator.classList.toggle('dragging',active);
            centerGuide.classList.toggle('dragging',active);
          };
          draggable(img,figure,{x:bgTransform.x,y:bgTransform.y},v=>options.onBackgroundMove(panel.id,clampBg(v)),applyBgPosition,setDragging);
          draggable(pivotIndicator,figure,{x:bgTransform.x,y:bgTransform.y},v=>options.onBackgroundMove(panel.id,clampBg(v)),applyBgPosition,setDragging);
          if(onSelectElement){
            pivotIndicator.addEventListener('click',e=>{
              e.stopPropagation();
              onSelectElement({type:'background',id:'background',panelId:panel.id,fromHandle:true},e);
            });
          }
          figure.append(pivotIndicator);
        }
        background.append(img);
      }
      let bgCanvas=null;
      const pwLogical=Math.max(120,Math.round(rect.w*width));
      const phLogical=Math.max(120,Math.round(rect.h*height));
      const renderScale=Math.min(1.6,Math.max(0.8,560/Math.max(pwLogical,phLogical)));
      const cw=Math.round(pwLogical*renderScale),ch=Math.round(phLogical*renderScale);
      if(!composite&&panel.background.options?.cutout&&panel.background.options.cutout!=='none'){
        bgCanvas=node('canvas','panel-preset-bg panel-bg-cutout-overlay');
        bgCanvas.setAttribute('aria-hidden','true');
        bgCanvas.style.position='absolute';
        bgCanvas.style.inset='0';
        bgCanvas.style.pointerEvents='none';
        renderCutoutToCanvasElement(bgCanvas,panel.background,cw,ch);
        background.append(bgCanvas);
      }
      if(options.onBackgroundCenterMove&&presetUsesCenterHandle(panel.background.type,panel.background.options)){
        const resolved=resolveBackgroundOptions('white',panel.background.options);
        const center=resolved.center;
        const clampCenter=v=>({x:Math.max(-0.5,Math.min(1.5,v.x)),y:Math.max(-0.5,Math.min(1.5,v.y))});
        const handle=node('button',`bg-center-handle${isBgActive?' active-scope':''}`);
        handle.type='button';handle.title='フラッシュ・白抜きの中心をドラッグして移動';
        handle.style.left=`${Number((center.x*100).toFixed(2))}%`;handle.style.top=`${Number((center.y*100).toFixed(2))}%`;
        handle.dataset.layer='background';
        draggable(handle,figure,center,v=>options.onBackgroundCenterMove(panel.id,clampCenter(v)),(el,pos)=>{
          const c=clampCenter(pos);
          el.style.left=`${Number((c.x*100).toFixed(2))}%`;el.style.top=`${Number((c.y*100).toFixed(2))}%`;
          if(bgCanvas){
            const previewBg={...panel.background,options:{...(panel.background.options??{}),center:c}};
            renderCutoutToCanvasElement(bgCanvas,previewBg,Math.max(96,Math.round(cw*0.55)),Math.max(96,Math.round(ch*0.55)));
          }
        });
        if(onSelectElement){
          handle.addEventListener('click',e=>{
            e.stopPropagation();
            onSelectElement({type:'background',id:'background',panelId:panel.id,fromHandle:true},e);
          });
        }
        figure.append(handle);
      }
    } else if(isPresetBackgroundType(panel.background.type)) {
      const isLegacyCssOnly=LEGACY_BASIC_BACKGROUND_TYPES.includes(panel.background.type)&&!hasCustomBackgroundOptions(panel.background);
      let bgCanvas=null;
      const pwLogical=Math.max(120,Math.round(rect.w*width));
      const phLogical=Math.max(120,Math.round(rect.h*height));
      const renderScale=Math.min(1.6,Math.max(0.8,560/Math.max(pwLogical,phLogical)));
      const cw=Math.round(pwLogical*renderScale),ch=Math.round(phLogical*renderScale);
      if(!isLegacyCssOnly){
        bgCanvas=node('canvas','panel-preset-bg');
        bgCanvas.setAttribute('aria-hidden','true');
        renderPresetToCanvasElement(bgCanvas,panel.background,cw,ch);
        background.append(bgCanvas);
      }
      if(options.onBackgroundCenterMove&&presetUsesCenterHandle(panel.background.type,panel.background.options)){
        const resolved=resolveBackgroundOptions(panel.background.type,panel.background.options);
        const center=resolved.center;
        const clampCenter=v=>({x:Math.max(-0.5,Math.min(1.5,v.x)),y:Math.max(-0.5,Math.min(1.5,v.y))});
        const handle=node('button',`bg-center-handle${isBgActive?' active-scope':''}`);
        handle.type='button';handle.title='背景パターンの中心をドラッグして移動';
        handle.style.left=`${Number((center.x*100).toFixed(2))}%`;handle.style.top=`${Number((center.y*100).toFixed(2))}%`;
        handle.dataset.layer='background';
        draggable(handle,figure,center,v=>options.onBackgroundCenterMove(panel.id,clampCenter(v)),(el,pos)=>{
          const c=clampCenter(pos);
          el.style.left=`${Number((c.x*100).toFixed(2))}%`;el.style.top=`${Number((c.y*100).toFixed(2))}%`;
          if(bgCanvas){
            const previewBg={...panel.background,options:{...(panel.background.options??{}),center:c}};
            renderPresetToCanvasElement(bgCanvas,previewBg,Math.max(96,Math.round(cw*0.55)),Math.max(96,Math.round(ch*0.55)));
          }
        });
        if(onSelectElement){
          handle.addEventListener('click',e=>{
            e.stopPropagation();
            onSelectElement({type:'background',id:'background',panelId:panel.id,fromHandle:true},e);
          });
        }
        figure.append(handle);
      }
    }
    const characterNodes=[];
    const breakoutNodes=[];
    let hasBreakoutChar = false;
    for(const layer of panelLayers(panel).filter(layer=>layer.type==='character')) {
      const transform=layer.transform??panel.layout,path=layer.source==='primary'||!panel.layers?(panel.asset?.locked?panel.asset.file:(stages.segment?.file??stages.line?.file??'')):layer.asset;
      if(!path&&!options.nameMode)continue;
      const isCharActive=activeItem?.type==='character'&&activeItem?.id===layer.id&&activeItem?.panelId===panel.id;
      const character=options.nameMode?node('span',`panel-character name-character${isCharActive?' active-scope':''}`):node('img',`panel-character${isCharActive?' active-scope':''}`);character.dataset.layer='character';character.dataset.layerId=layer.id;
      if(options.nameMode){
        const id=layer.character_id??panel.visual.character;
        character.textContent=master.characters.find(item=>item.id===id)?.name??id;
      }else{
        character.src=path;character.alt='';
      }
      character.draggable=false;
      if(layer.frame_aligned){
        character.style.left='0';character.style.top='0';character.style.width='100%';character.style.height='100%';character.style.objectFit='contain';
        character.style.transform=transform.flip?'scaleX(-1)':'none';
      }else{
        character.style.left=`${transform.x*100}%`;character.style.top=`${transform.y*100}%`;character.style.width=`${transform.scale*46}%`;character.style.transform=`translateX(-50%) scaleX(${transform.flip?-1:1})`;
      }
      const clip = layer.clip ?? 'panel';
      const isBreakout = clip === 'page' || clip === 'bleed' || (transform.z !== undefined && transform.z < 0);
      if (isBreakout) {
        hasBreakoutChar = true;
        character.classList.add('panel-character-breakout');
        const baseZ = (transform.z !== undefined && transform.z < 0) ? Math.abs(transform.z) : (transform.z ?? 1);
        character.style.zIndex = baseZ + 20;
        breakoutNodes.push(character);
      } else {
        if(transform.z!==undefined&&transform.z!==0) {
          character.style.zIndex=transform.z;
        }
        characterNodes.push(character);
      }
      const isLocked = Boolean(layer.locked);
      if(isLocked){
        character.classList.add('is-locked');
      }
      if(options.onCharacterMove && !isLocked)draggable(character,figure,{x:transform.x,y:transform.y},(v,evt)=>options.onCharacterMove(panel.id,layer.id,v,evt));
      if(onSelectElement){
        character.addEventListener('click',e=>{
          if(character.tagName==='IMG'&&isPixelTransparent(character,e.clientX,e.clientY)){
            character.style.pointerEvents='none';
            const under=document.elementFromPoint(e.clientX,e.clientY);
            character.style.pointerEvents='';
            if(under&&under!==character){
              e.stopPropagation();
              under.dispatchEvent(new MouseEvent('click',e));
              return;
            }
          }
          e.stopPropagation();
          onSelectElement({type:'character',id:layer.id,panelId:panel.id},e);
        });
      }
    }
    const isAnyEffectActive=activeItem?.type==='effect'&&activeItem?.panelId===panel.id;
    const effect=node('div',`panel-effects effect-${staticEffect(panel)}${isAnyEffectActive?' active-scope':''}`);effect.dataset.layer='effects';effect.append(effectsSVG(panel.effects));
    const panelBody = node('div', 'panel-body');
    if(composite&&!options.nameMode)panelBody.append(background);else panelBody.append(background,...characterNodes,effect);
    figure.append(panelBody,...breakoutNodes);
    const isSelected = options.selected === panel.id;
    if(hasBreakoutChar){
      figure.classList.add('has-breakout');
      figure.style.overflow='visible';
      figure.style.isolation='auto';
      figure.style.zIndex=isSelected?'35':'15';
    }else if(isSelected){
      figure.style.zIndex='30';
    }
    if(options.onEffectCenterMove&&Array.isArray(panel.effects))for(const item of panel.effects.filter(item=>item.preset==='focus')){
      const isEffectActive=activeItem?.type==='effect'&&activeItem?.id===item.id&&activeItem?.panelId===panel.id;
      const center=item.center??{x:.5,y:.5},handle=node('button',`effect-center-handle${isEffectActive?' active-scope':''}`);
      handle.type='button';handle.title='集中線の中心';handle.style.left=`${center.x*100}%`;handle.style.top=`${center.y*100}%`;handle.dataset.layer='effects';handle.dataset.effectId=item.id;
      draggable(handle,figure,center,v=>options.onEffectCenterMove(panel.id,item.id,{x:Math.max(0,Math.min(1,v.x)),y:Math.max(0,Math.min(1,v.y))}));
      if(onSelectElement){
        handle.addEventListener('click',e=>{
          e.stopPropagation();
          onSelectElement({type:'effect',id:item.id,panelId:panel.id},e);
        });
      }
      figure.append(handle);
    }
    if(Array.isArray(panel.screen_text)){
      for(const st of panel.screen_text){
        const textSpan=node('div','screen-text-overlay');
        textSpan.textContent=st.text;
        textSpan.style.position='absolute';
        textSpan.style.zIndex='25';
        textSpan.style.color=st.color??'#111';
        textSpan.style.fontFamily=st.font_family==='serif'?'serif':'sans-serif';
        textSpan.style.fontSize=`${st.font_size??16}px`;
        textSpan.style.fontWeight=st.font_weight?String(st.font_weight):'700';
        textSpan.style.textShadow='0 0 3px rgba(255,254,250,.96), 0 0 6px rgba(255,254,250,.92)';
        textSpan.style.pointerEvents='none';
        if(st.anchor==='panel'&&st.rect){
          textSpan.style.left=`${st.rect.x*100}%`;
          textSpan.style.top=`${st.rect.y*100}%`;
          textSpan.style.width=`${st.rect.w*100}%`;
          textSpan.style.height=`${st.rect.h*100}%`;
          if(st.rotation)textSpan.style.transform=`rotate(${st.rotation}deg)`;
        }else if(st.anchor==='scene'&&st.quad){
          const avgX=(st.quad[0][0]+st.quad[1][0]+st.quad[2][0]+st.quad[3][0])/4;
          const avgY=(st.quad[0][1]+st.quad[1][1]+st.quad[2][1]+st.quad[3][1])/4;
          textSpan.style.left=`calc(50% + ${avgX*50}%)`;
          textSpan.style.top=`calc(50% + ${avgY*50}%)`;
        }
        figure.append(textSpan);
      }
    }
    const caption=node('figcaption','sr-only');const direction=node('p');direction.textContent=panel.direction;caption.append(direction);
    
    // セリフ・SFX用コンテナ（枠線を飛び越えてはみ出せるよう最前面レイヤーへ配置）
    const dialogueGroup=node('div','panel-dialogue-group');
    dialogueGroup.dataset.panelId=panel.id;
    dialogueGroup.style.cssText=`left:${rect.x*100}%;top:${rect.y*100}%;width:${rect.w*100}%;height:${rect.h*100}%;`;
    
    const pw=rect.w*width,ph=rect.h*height,strokeLogical=computeBalloonStrokeWidth(width);
    for(const dialogue of panel.dialogue) {
      const box=dialogue.balloon,balloon=node('div','panel-balloon');balloon.dataset.dialogueId=dialogue.id;balloon.dataset.panelId=panel.id;
      const isDialogueActive=activeItem?.type==='dialogue'&&activeItem?.id===dialogue.id&&activeItem?.panelId===panel.id;
      if(isDialogueActive)balloon.classList.add('active-scope');
      balloon.style.cssText=`left:${box.x*100}%;top:${box.y*100}%;width:${box.w*100}%;height:${box.h*100}%;--balloon-x:${box.x*100}%;--balloon-w:${box.w*100}%;`;
      balloon.addEventListener('click',e=>{
        e.stopPropagation();
        if(onSelectElement)onSelectElement({type:'dialogue',id:dialogue.id,panelId:panel.id},e);
        else if(options.onSelect)options.onSelect(panel.id);
      });
      const logicalW=Math.max(12,box.w*pw),logicalH=Math.max(12,box.h*ph);
      const shapeNode=svgNode('svg',{class:'panel-balloon-svg','aria-hidden':'true'});shapeNode.dataset.layer='balloon';
      renderBalloonShapeSVG(shapeNode,dialogue,logicalW,logicalH,strokeLogical);
      balloon.append(shapeNode);
      const canvas=node('canvas','dialogue-canvas');canvas.setAttribute('aria-hidden','true');canvas.dataset.layer='text';balloon.append(canvas);
      const locale=options.locale??'ja',text=dialogueText(master,dialogue,locale),mode=locale==='ja'||locale.startsWith('zh')?dialogue.direction:'horizontal';
      const dialogueStyle={
        ...master.style.text,
        ...(dialogue.font_size!==undefined?{font_size:dialogue.font_size}:{}),
        ...(dialogue.font_weight!==undefined?{font_weight:dialogue.font_weight}:{})
      };
      const canvasArgs=[canvas,text,dialogueStyle,mode,{paddingRatio:balloonPaddingRatio(box.shape),halo:normalizeBalloonShape(box.shape)==='none'}];
      canvases.push(canvasArgs);
      const entry={balloon,shapeNode,dialogue,strokeLogical,curW:logicalW,curH:logicalH,panelW:pw,panelH:ph,canvasArgs,previewBox:null};
      balloonEntries.push(entry);
      const p=node('p','dialogue');p.dataset.speaker=dialogue.speaker;p.lang=locale;
      p.textContent=`${master.characters.find(c=>c.id===dialogue.speaker)?.name??dialogue.speaker}：${text}`;caption.append(p);
      if(options.onBalloonMove)draggable(balloon,dialogueGroup,{x:box.x,y:box.y},v=>options.onBalloonMove(panel.id,dialogue.id,{x:Math.max(-2,Math.min(2,Math.round(v.x*100)/100)),y:Math.max(-2,Math.min(2,Math.round(v.y*100)/100))}),(el,v)=>{el.style.left=`${v.x*100}%`;el.style.top=`${v.y*100}%`;refreshBalloonPreview(entry,{...(entry.previewBox??box),x:v.x,y:v.y},false);});
      if(options.onBalloonResize)attachResizeHandles(balloon,dialogueGroup,()=>({...(entry.previewBox??{x:box.x,y:box.y,w:box.w,h:box.h})}),{onPreview:nextBox=>refreshBalloonPreview(entry,nextBox,true),onCommit:nextBox=>{entry.previewBox=nextBox;options.onBalloonResize(panel.id,dialogue.id,nextBox);}});
      dialogueGroup.append(balloon);
      const tailStyle=resolveTailStyle(box);
      if(box.tail&&tailStyle!=='none'&&options.onBalloonTailMove){const handle=node('button',`balloon-tail-handle${isDialogueActive?' active-scope':''}`);handle.type='button';handle.title='吹き出しの先端';handle.style.left=`${box.tail.x*100}%`;handle.style.top=`${box.tail.y*100}%`;handle.dataset.layer='balloon';handle.dataset.dialogueId=dialogue.id;draggable(handle,dialogueGroup,box.tail,v=>options.onBalloonTailMove(panel.id,dialogue.id,{x:Math.max(-2,Math.min(2,Math.round(v.x*100)/100)),y:Math.max(-2,Math.min(2,Math.round(v.y*100)/100))}));if(onSelectElement){handle.addEventListener('click',e=>{e.stopPropagation();onSelectElement({type:'dialogue',id:dialogue.id,panelId:panel.id},e);});}dialogueGroup.append(handle);}
    }
    for(const sfx of panel.sfx??[]) {
      const isSfxActive=activeItem?.type==='sfx'&&activeItem?.id===sfx.id&&activeItem?.panelId===panel.id;
      const item=node('div',`panel-sfx sfx-${sfx.font_family}${isSfxActive?' active-scope':''}`);item.dataset.layer='text';item.dataset.sfxId=sfx.id;item.dataset.panelId=panel.id;
      item.style.cssText=`left:${sfx.x*100}%;top:${sfx.y*100}%;width:${sfx.w*100}%;height:${sfx.h*100}%;transform:rotate(${sfx.rotation}deg);color:${sfx.color??'#1d1d1d'};`;
      item.addEventListener('click',e=>{
        e.stopPropagation();
        if(onSelectElement)onSelectElement({type:'sfx',id:sfx.id,panelId:panel.id},e);
        else if(options.onSelect)options.onSelect(panel.id);
      });
      const sfxLocale=options.locale??'ja',sfxText=dialogueText(master,sfx,sfxLocale);
      if(!options.nameMode&&sfx.image&&sfxLocale==='ja'){const image=node('img');image.src=sfx.image;image.alt=sfxText;image.draggable=false;item.append(image);}else{
        const label=node('span');
        label.textContent=sfxText;
        if(sfx.font_size!==undefined&&Number.isFinite(Number(sfx.font_size))){
          const sfxSize=Number(sfx.font_size);
          label.style.fontSize=`${sfxSize}px`;
          item.dataset.fontSize=String(sfxSize);
          sfxEntries.push({label,fontSize:sfxSize});
        }
        if(sfx.font_weight!==undefined&&Number.isFinite(Number(sfx.font_weight))){
          const sfxWeight=Math.round(Number(sfx.font_weight));
          label.style.fontWeight=String(sfxWeight);
          const strokeEm=sfxWeight>400?Number((((sfxWeight-400)/500)*0.045).toFixed(4)):0;
          label.style.webkitTextStroke=strokeEm>0?`${strokeEm}em currentColor`:'0px';
          item.dataset.fontWeight=String(sfxWeight);
        }
        item.append(label);
      }
      let sfxBox={x:sfx.x,y:sfx.y,w:sfx.w,h:sfx.h};
      if(options.onSfxMove)draggable(item,dialogueGroup,{x:sfx.x,y:sfx.y},v=>options.onSfxMove(panel.id,sfx.id,{x:Math.max(-2,Math.min(2,Math.round(v.x*100)/100)),y:Math.max(-2,Math.min(2,Math.round(v.y*100)/100))}),(el,v)=>{el.style.left=`${v.x*100}%`;el.style.top=`${v.y*100}%`;sfxBox={...sfxBox,x:v.x,y:v.y};});
      if(options.onSfxResize)attachResizeHandles(item,dialogueGroup,()=>({...sfxBox}),{rotation:sfx.rotation??0,onPreview:nextBox=>{sfxBox=nextBox;},onCommit:nextBox=>{sfxBox=nextBox;options.onSfxResize(panel.id,sfx.id,nextBox);}});
      dialogueGroup.append(item);
    }
    dialogueLayer.append(dialogueGroup);
    figure.append(caption);
    if(options.labels){
      const label=node('span','panel-index');label.textContent=String(panel.layout.slot).padStart(2,'0');figure.append(label);
      const effectsList=Array.isArray(panel.effects)?panel.effects:(panel.effects&&panel.effects!=='none'?[{id:'legacy',preset:panel.effects}]:[]);
      if(effectsList.length&&onSelectElement){
        const firstEffect=effectsList[0];
        const isEffActive=activeItem?.type==='effect'&&activeItem?.panelId===panel.id;
        const chip=node('button',`panel-effect-chip${isEffActive?' active-scope':''}`);
        chip.type='button';chip.dataset.layer='effects';chip.title='効果を編集';
        chip.textContent=`効果(${effectsList.length})`;
        chip.addEventListener('click',e=>{
          e.stopPropagation();
          onSelectElement({type:'effect',id:firstEffect.id,panelId:panel.id},e);
        });
        figure.append(chip);
      }
    }
    if(shape){
      panelBody.style.clipPath='polygon('+shape.localPoints.map(([x,y])=>x*100+'% '+y*100+'%').join(',')+')';
      if(!hasBreakoutChar){
        figure.style.clipPath='polygon('+shape.localPoints.map(([x,y])=>x*100+'% '+y*100+'%').join(',')+')';
      }else{
        figure.style.clipPath='none';
      }
      const ns='http://www.w3.org/2000/svg';
      const svg=document.createElementNS(ns,'svg');
      svg.setAttribute('class','panel-polygon-border');
      svg.setAttribute('aria-hidden','true');
      svg.setAttribute('viewBox','0 0 '+bounds.w+' '+bounds.h);
      svg.setAttribute('preserveAspectRatio','none');
      const polygon=document.createElementNS(ns,'polygon');
      polygon.setAttribute('points',shape.points.map(([x,y])=>[x-bounds.x,y-bounds.y].join(',')).join(' '));
      svg.append(polygon);
      figure.append(svg);
      for(const item of caption.children)transcript.append(item.cloneNode(true));
    }
    section.append(figure);
  }
  section.append(dialogueLayer);
  container.append(section);
  if(transcript)container.append(transcript);
  const applySfxSizes=secRect=>{
    if(!sfxEntries.length||secRect.width<=1)return;
    const pageScale=secRect.width/width;
    for(const entry of sfxEntries)entry.label.style.fontSize=`${Math.max(6,Number((entry.fontSize*pageScale).toFixed(2)))}px`;
  };
  applySfxSizes(section.getBoundingClientRect());
  let destroyed=false;
  const redraw=()=>{
    if(destroyed)return;
    const secRect=section.getBoundingClientRect();
    if(secRect.width>1){
      const pageScale=secRect.width/width;
      applySfxSizes(secRect);
      for(const entry of balloonEntries){
        const bRect=entry.balloon.getBoundingClientRect();
        if(bRect.width<1||bRect.height<1)continue;
        const sourceDialogue=entry.previewBox?{...entry.dialogue,balloon:{...entry.dialogue.balloon,...entry.previewBox}}:entry.dialogue;
        const actualW=entry.previewBox?Math.max(12,entry.previewBox.w*entry.panelW):Math.max(12,bRect.width/pageScale);
        const actualH=entry.previewBox?Math.max(12,entry.previewBox.h*entry.panelH):Math.max(12,bRect.height/pageScale);
        if(entry.previewBox||Math.abs(actualW-entry.curW)/entry.curW>0.015||Math.abs(actualH-entry.curH)/entry.curH>0.015){
          entry.curW=actualW;entry.curH=actualH;
          renderBalloonShapeSVG(entry.shapeNode,sourceDialogue,actualW,actualH,entry.strokeLogical);
        }
      }
    }
    canvases.forEach(args=>drawDialogue(...args));
  };
  const observer=new ResizeObserver(redraw);observer.observe(section);
  requestAnimationFrame(redraw);document.fonts?.ready?.then(redraw);
  return {element:section,destroy:()=>{destroyed=true;observer.disconnect();}};
}
export function renderReader(container,master,manifest,options={}) {
  container.replaceChildren();const article=node('article','manga-reader');const title=node('h1','reader-title');title.textContent=master.title;article.append(title);
  const renders=master.pages.map(page=>renderPage(article,master,page,manifest,options));container.append(article);
  return ()=>renders.forEach(r=>r.destroy());
}

const SFX_FONT_MAP={
  rock:'"RocknRoll One", "Yu Gothic", sans-serif',
  reggae:'"Reggae One", "Yu Gothic", sans-serif',
  gothic:'"Dela Gothic One", "Yu Gothic", sans-serif',
  rampart:'"Rampart One", "Yu Gothic", sans-serif'
};

function loadImage(src) {
  if(!src)return Promise.resolve(null);
  return new Promise(resolve=>{
    const img=new Image();
    img.crossOrigin='anonymous';
    img.onload=()=>resolve(img);
    img.onerror=()=>resolve(null);
    img.src=src;
  });
}

function drawPanelEffectsToContext(ctx,effects,px,py,pw,ph) {
  const list=typeof effects==='string'?[{preset:effects}]:effects??[];
  if(!list.length)return;
  ctx.save();
  ctx.translate(px,py);
  for(const effect of list){
    const type=effect.preset,intensity=effect.intensity??.5;
    if(type==='tone'){
      ctx.save();
      ctx.fillStyle='rgba(104,104,104,0.16)';
      for(let y=2;y<ph;y+=5)for(let x=2;x<pw;x+=5)ctx.fillRect(x,y,1.1,1.1);
      ctx.restore();
    }else if(type==='speed'){
      ctx.save();
      ctx.scale(pw/800,ph/500);
      ctx.strokeStyle='#252525';
      ctx.globalAlpha=Math.min(1,.08+intensity*.35);
      for(let i=0;i<35;i++){
        ctx.lineWidth=i%4===0?2:.5;
        ctx.beginPath();ctx.moveTo(0,i*15);ctx.lineTo(800,i*15-110);ctx.stroke();
      }
      ctx.restore();
    }else if(type==='focus'){
      ctx.save();
      ctx.scale(pw/800,ph/500);
      const cx=(effect.center?.x??.5)*800,cy=(effect.center?.y??.5)*500;
      ctx.strokeStyle='#252525';
      ctx.globalAlpha=Math.min(1,.12+intensity*.5);
      for(let i=0;i<90;i++){
        const a=i*Math.PI/45;
        ctx.lineWidth=i%3===0?2:.7;
        ctx.beginPath();
        ctx.moveTo(cx+Math.cos(a)*260,cy+Math.sin(a)*150);
        ctx.lineTo(cx+Math.cos(a)*800,cy+Math.sin(a)*700);
        ctx.stroke();
      }
      ctx.restore();
    }
  }
  ctx.restore();
}

function drawBalloonGeometryToContext(ctx,geometry,bx,by,strokeLogical) {
  ctx.save();
  ctx.translate(bx,by);
  for(const item of geometry.elements){
    ctx.save();
    const a=item.attrs??{};
    if(a['stroke-dasharray']){
      ctx.setLineDash(String(a['stroke-dasharray']).trim().split(/\s+/).map(Number).filter(n=>Number.isFinite(n)));
    }
    ctx.lineJoin=a['stroke-linejoin']||'round';
    ctx.lineCap=a['stroke-linecap']||'round';
    ctx.lineWidth=Number(a['stroke-width']??strokeLogical);
    if(item.tag==='path'&&typeof Path2D==='function'){
      const path2d=new Path2D(a.d);
      if(a.fill&&a.fill!=='none'){ctx.fillStyle=a.fill;ctx.fill(path2d);}
      if(a.stroke&&a.stroke!=='none'){ctx.strokeStyle=a.stroke;ctx.stroke(path2d);}
    }else if(item.tag==='ellipse'){
      ctx.beginPath();
      ctx.ellipse(Number(a.cx),Number(a.cy),Math.max(.5,Number(a.rx)),Math.max(.5,Number(a.ry)),0,0,Math.PI*2);
      if(a.fill&&a.fill!=='none'){ctx.fillStyle=a.fill;ctx.fill();}
      if(a.stroke&&a.stroke!=='none'){ctx.strokeStyle=a.stroke;ctx.stroke();}
    }
    ctx.restore();
  }
  ctx.restore();
}

/**
 * Renders a single manga page (background, characters, effects, borders,
 * balloons, vertical/horizontal dialogue with ruby, and SFX) onto an HTMLCanvasElement.
 */
export async function renderPageToCanvas(master,page,manifest,options={}) {
  try{await document.fonts?.ready;}catch{}
  const locale=options.locale??'ja';
  const scale=Math.max(.5,Math.min(4,Number(options.scale)||2));
  const W=Number(master.page_size?.width)||800;
  const H=Number(master.page_size?.height)||1100;
  const bleeds = Object.fromEntries(page.panels.filter(p=>p.bleed).map(p=>[p.id, p.bleed]));
  const geomOptions = (page.trim || Object.keys(bleeds).length > 0) ? { trim: page.trim, bleed_mm: page.bleed_mm, bleeds } : {};
  const geometry=page.composition?computePanelGeometry(page.composition,{width:W,height:H},page.panels.map(p=>p.id),undefined,geomOptions):null;

  // Collect and preload all images required for this page
  const urls=new Set();
  for(const panel of page.panels){
    const stages=manifest?.panels?.[panel.id]?.stages??{};
    const composite=panel.background?.composite===true;
    if(panel.background?.type==='image'){
      const bgSrc=panel.background.file??(composite?'':stages.background?.file)??'';
      if(bgSrc)urls.add(bgSrc);
    }
    if(!composite){
      for(const layer of panelLayers(panel).filter(l=>l.type==='character')){
        const path=layer.source==='primary'||!panel.layers?(panel.asset?.locked?panel.asset.file:(stages.segment?.file??stages.line?.file??'')):layer.asset;
        if(path)urls.add(path);
      }
    }
    for(const sfx of panel.sfx??[]){
      if(sfx.image&&locale==='ja')urls.add(sfx.image);
    }
  }
  const imageMap=new Map();
  await Promise.all([...urls].map(async url=>{
    const img=await loadImage(url);
    if(img)imageMap.set(url,img);
  }));

  const canvas=document.createElement('canvas');
  canvas.width=Math.round(W*scale);
  canvas.height=Math.round(H*scale);
  const ctx=canvas.getContext('2d');
  ctx.scale(scale,scale);

  // Page base paper color
  ctx.fillStyle='#fffefa';
  ctx.fillRect(0,0,W,H);

  // 1. Render all panels (background + character layers + effects + borders)
  const breakoutCanvasChars = [];
  for(const panel of page.panels){
    const shape=geometry?.get(panel.id);
    const bounds=shape?.bounds;
    const rect=bounds?{x:bounds.x/W,y:bounds.y/H,w:bounds.w/W,h:bounds.h/H}:panelRect(page,panel);
    const px=rect.x*W,py=rect.y*H,pw=rect.w*W,ph=rect.h*H;
    const stages=manifest?.panels?.[panel.id]?.stages??{};
    const composite=panel.background?.composite===true;
    const bgTransform=panel.background?.transform??{x:0,y:0,scale:1,flip:false,z:0};

    ctx.save();
    ctx.beginPath();
    if(shape?.points?.length){
      shape.points.forEach(([vx,vy],idx)=>{if(idx===0)ctx.moveTo(vx,vy);else ctx.lineTo(vx,vy);});
      ctx.closePath();
    }else{
      ctx.rect(px,py,pw,ph);
    }
    ctx.clip();

    // Panel base fill
    ctx.fillStyle='#ffffff';
    ctx.fillRect(px,py,pw,ph);

    // Background
    if(panel.background?.type==='image'){
      const bgSrc=panel.background.file??(composite?'':stages.background?.file)??'';
      const img=imageMap.get(bgSrc);
      if(img&&img.naturalWidth>0&&img.naturalHeight>0){
        const boxW=pw*(bgTransform.scale??1),boxH=ph*(bgTransform.scale??1);
        const imgRatio=img.naturalWidth/img.naturalHeight,boxRatio=boxW/boxH;
        const drawW=imgRatio>boxRatio?boxW:boxH*imgRatio;
        const drawH=imgRatio>boxRatio?boxW/imgRatio:boxH;
        const cx=px+(.5+(bgTransform.x??0))*pw;
        const cy=py+(.5+(bgTransform.y??0))*ph;
        ctx.save();
        ctx.translate(cx,cy);
        ctx.scale(bgTransform.flip?-1:1,1);
        ctx.drawImage(img,-drawW/2,-drawH/2,drawW,drawH);
        ctx.restore();
      }
      if(!composite&&panel.background?.options?.cutout&&panel.background.options.cutout!=='none'){
        drawCutoutOverlay(ctx,panel.background,px,py,pw,ph);
      }
    }else{
      drawPresetBackground(ctx,panel.background,px,py,pw,ph);
    }

    // Characters & Effects (when not a single composite image)
    if(!composite){
      const chars=panelLayers(panel).filter(l=>l.type==='character').slice().sort((a,b)=>(a.transform?.z??0)-(b.transform?.z??0));
      for(const layer of chars){
        const transform=layer.transform??panel.layout;
        const clip=layer.clip??'panel';
        const isBreakout=clip==='page'||clip==='bleed'||(transform&&transform.z!==undefined&&transform.z<0);
        if(isBreakout){
          breakoutCanvasChars.push({ panel, layer, transform, stages, px, py, pw, ph });
          continue;
        }
        const path=layer.source==='primary'||!panel.layers?(panel.asset?.locked?panel.asset.file:(stages.segment?.file??stages.line?.file??'')):layer.asset;
        const img=imageMap.get(path);
        if(!img||!img.naturalWidth||!img.naturalHeight)continue;
        ctx.save();
        if(layer.frame_aligned){
          const boxW=pw*(transform.scale??1),boxH=ph*(transform.scale??1);
          const imgRatio=img.naturalWidth/img.naturalHeight,boxRatio=boxW/boxH;
          const drawW=imgRatio>boxRatio?boxW:boxH*imgRatio;
          const drawH=imgRatio>boxRatio?boxW/imgRatio:boxH;
          ctx.translate(px+pw/2,py+ph/2);
          ctx.scale(transform.flip?-1:1,1);
          ctx.drawImage(img,-drawW/2,-drawH/2,drawW,drawH);
        }else{
          const cw=pw*(transform.scale??1)*.46;
          const ch=cw*(img.naturalHeight/img.naturalWidth);
          const cx=px+(transform.x??.5)*pw;
          const cy=py+(transform.y??0)*ph;
          ctx.translate(cx,cy);
          ctx.scale(transform.flip?-1:1,1);
          ctx.drawImage(img,-cw/2,0,cw,ch);
        }
        ctx.restore();
      }
      drawPanelEffectsToContext(ctx,panel.effects,px,py,pw,ph);
    }
    ctx.restore();

    // Panel border
    ctx.save();
    ctx.strokeStyle='#252525';
    if(shape?.points?.length){
      ctx.lineWidth=4;
      ctx.lineJoin='miter';
      ctx.beginPath();
      shape.points.forEach(([vx,vy],idx)=>{if(idx===0)ctx.moveTo(vx,vy);else ctx.lineTo(vx,vy);});
      ctx.closePath();
      ctx.stroke();
    }else{
      ctx.lineWidth=2;
      ctx.strokeRect(px+1,py+1,Math.max(0,pw-2),Math.max(0,ph-2));
    }
    ctx.restore();
  }

  // 1.5. Render breakout character layers across all panels and borders
  for(const item of breakoutCanvasChars){
    const { panel, layer, transform, stages, px, py, pw, ph } = item;
    const path=layer.source==='primary'||!panel.layers?(panel.asset?.locked?panel.asset.file:(stages.segment?.file??stages.line?.file??'')):layer.asset;
    const img=imageMap.get(path);
    if(!img||!img.naturalWidth||!img.naturalHeight)continue;
    const cw=pw*(transform.scale??1)*.46;
    const ch=cw*(img.naturalHeight/img.naturalWidth);
    const cx=px+(transform.x??.5)*pw;
    const cy=py+(transform.y??0)*ph;
    ctx.save();
    ctx.translate(cx,cy);
    ctx.scale(transform.flip?-1:1,1);
    ctx.drawImage(img,-cw/2,0,cw,ch);
    ctx.restore();
  }

  // 2. Render foreground dialogue layer (balloons + dialogue text + SFX) across all panels
  const strokeLogical=computeBalloonStrokeWidth(W);
  for(const panel of page.panels){
    const shape=geometry?.get(panel.id);
    const bounds=shape?.bounds;
    const rect=bounds?{x:bounds.x/W,y:bounds.y/H,w:bounds.w/W,h:bounds.h/H}:panelRect(page,panel);
    const px=rect.x*W,py=rect.y*H,pw=rect.w*W,ph=rect.h*H;

    for(const dialogue of panel.dialogue??[]){
      const box=dialogue.balloon;
      const bx=px+box.x*pw,by=py+box.y*ph;
      const bw=Math.max(12,box.w*pw),bh=Math.max(12,box.h*ph);
      const tailStyle=resolveTailStyle(box);
      const tail=tailStyle!=='none'&&box.tail
        ?{style:tailStyle,tip:{x:((box.tail.x-box.x)/Math.max(box.w,.01))*bw,y:((box.tail.y-box.y)/Math.max(box.h,.01))*bh}}
        :null;
      const balloonGeom=buildBalloonGeometry({shape:box.shape,width:bw,height:bh,tail,strokeWidth:strokeLogical});
      drawBalloonGeometryToContext(ctx,balloonGeom,bx,by,strokeLogical);

      const text=dialogueText(master,dialogue,locale);
      const mode=locale==='ja'||locale.startsWith('zh')?dialogue.direction:'horizontal';
      const dialogueStyle={
        ...master.style.text,
        ...(dialogue.font_size!==undefined?{font_size:dialogue.font_size}:{}),
        ...(dialogue.font_weight!==undefined?{font_weight:dialogue.font_weight}:{})
      };
      const textCanvas=document.createElement('canvas');
      const cw=bw*.9,ch=bh*.9;
      drawDialogue(textCanvas,text,dialogueStyle,mode,{
        width:cw,
        height:ch,
        ratio:scale,
        paddingRatio:balloonPaddingRatio(box.shape),
        halo:normalizeBalloonShape(box.shape)==='none'
      });
      if(textCanvas.width>0&&textCanvas.height>0){
        ctx.drawImage(textCanvas,bx+bw*.05,by+bh*.05,cw,ch);
      }
    }

    for(const sfx of panel.sfx??[]){
      const sx=px+sfx.x*pw,sy=py+sfx.y*ph,sw=sfx.w*pw,sh=sfx.h*ph;
      const sfxText=dialogueText(master,sfx,locale);
      ctx.save();
      ctx.translate(sx+sw/2,sy+sh/2);
      ctx.rotate(((Number(sfx.rotation)||0)*Math.PI)/180);
      const img=sfx.image&&locale==='ja'?imageMap.get(sfx.image):null;
      if(img&&img.naturalWidth>0&&img.naturalHeight>0){
        const r=img.naturalWidth/img.naturalHeight,br=sw/Math.max(1,sh);
        const dw=r>br?sw:sh*r,dh=r>br?sw/r:sh;
        ctx.drawImage(img,-dw/2,-dh/2,dw,dh);
      }else if(sfxText){
        const fontSize=Number.isFinite(Number(sfx.font_size))?Number(sfx.font_size):56;
        const fontWeight=Number.isFinite(Number(sfx.font_weight))?Math.round(Number(sfx.font_weight)):900;
        const family=SFX_FONT_MAP[sfx.font_family]||SFX_FONT_MAP.rock;
        ctx.font=`${fontWeight} ${fontSize}px ${family}`;
        ctx.textAlign='center';
        ctx.textBaseline='middle';
        const lines=String(sfxText).split('\n');
        const lineHeight=fontSize*.92;
        const startY=-((lines.length-1)*lineHeight)/2;
        lines.forEach((line,idx)=>{
          const ly=startY+idx*lineHeight;
          ctx.lineJoin='round';
          ctx.strokeStyle='#ffffff';
          ctx.lineWidth=Math.max(2.5,fontSize*.07);
          ctx.strokeText(line,0,ly);
          ctx.fillStyle=sfx.color??'#1d1d1d';
          ctx.fillText(line,0,ly);
        });
      }
      ctx.restore();
    }
  }

  return canvas;
}

/**
 * Renders all pages in master into a single vertical strip canvas for review/redlining.
 */
export async function renderVerticalStripToCanvas(master,manifest,options={}) {
  const pages=master.pages??[];
  const W=Number(master.page_size?.width)||800;
  const H=Number(master.page_size?.height)||1100;
  const gap=Number(options.gap??24);
  const rawTotalH=pages.length*H+Math.max(0,pages.length-1)*gap;
  const requestedScale=Math.max(.5,Math.min(4,Number(options.scale)||2));
  // Guard against browser max canvas height (~32767px)
  const safeScale=Math.min(requestedScale,Math.floor(30000/Math.max(1,rawTotalH)*100)/100||1);
  const pageCanvases=[];
  for(const page of pages){
    pageCanvases.push(await renderPageToCanvas(master,page,manifest,{...options,scale:safeScale}));
  }
  const strip=document.createElement('canvas');
  const pageW=Math.round(W*safeScale),pageH=Math.round(H*safeScale),gapPx=Math.round(gap*safeScale);
  strip.width=pageW;
  strip.height=pageCanvases.length*pageH+Math.max(0,pageCanvases.length-1)*gapPx;
  const ctx=strip.getContext('2d');
  ctx.fillStyle='#edece6';
  ctx.fillRect(0,0,strip.width,strip.height);
  pageCanvases.forEach((pc,idx)=>{
    ctx.drawImage(pc,0,idx*(pageH+gapPx));
  });
  return strip;
}

export function canvasToBlob(canvas,type='image/png',quality) {
  return new Promise((resolve,reject)=>{
    canvas.toBlob(blob=>{
      if(blob)resolve(blob);
      else reject(new Error('画像の書き出しに失敗しました'));
    },type,quality);
  });
}

const CRC_TABLE=(()=>{
  const table=new Uint32Array(256);
  for(let i=0;i<256;i++){
    let c=i;
    for(let k=0;k<8;k++)c=(c&1)?(0xedb88320^(c>>>1)):(c>>>1);
    table[i]=c>>>0;
  }
  return table;
})();

function crc32Bytes(bytes) {
  let c=0xffffffff;
  for(let i=0;i<bytes.length;i++)c=CRC_TABLE[(c^bytes[i])&0xff]^(c>>>8);
  return (c^0xffffffff)>>>0;
}

/**
 * Browser-compatible stored ZIP builder accepting `{ [filename]: Uint8Array }`.
 */
export function buildStoredZip(files) {
  const encoder=new TextEncoder();
  const localParts=[],centralParts=[];
  let offset=0,count=0;
  for(const [name,content] of Object.entries(files)){
    const filename=encoder.encode(name);
    const data=content instanceof Uint8Array?content:encoder.encode(String(content));
    const crc=crc32Bytes(data);
    const head=new Uint8Array(30);
    const hv=new DataView(head.buffer);
    hv.setUint32(0,0x04034b50,true);
    hv.setUint16(4,20,true);
    hv.setUint16(6,0x800,true);
    hv.setUint32(14,crc,true);
    hv.setUint32(18,data.byteLength,true);
    hv.setUint32(22,data.byteLength,true);
    hv.setUint16(26,filename.byteLength,true);
    localParts.push(head,filename,data);

    const central=new Uint8Array(46);
    const cv=new DataView(central.buffer);
    cv.setUint32(0,0x02014b50,true);
    cv.setUint16(4,20,true);
    cv.setUint16(6,20,true);
    cv.setUint16(8,0x800,true);
    cv.setUint32(16,crc,true);
    cv.setUint32(20,data.byteLength,true);
    cv.setUint32(24,data.byteLength,true);
    cv.setUint16(28,filename.byteLength,true);
    cv.setUint32(42,offset,true);
    centralParts.push(central,filename);

    offset+=head.byteLength+filename.byteLength+data.byteLength;
    count++;
  }
  const centralSize=centralParts.reduce((n,part)=>n+part.byteLength,0);
  const end=new Uint8Array(22);
  const ev=new DataView(end.buffer);
  ev.setUint32(0,0x06054b50,true);
  ev.setUint16(8,count,true);
  ev.setUint16(10,count,true);
  ev.setUint32(12,centralSize,true);
  ev.setUint32(16,offset,true);

  const total=offset+centralSize+end.byteLength;
  const out=new Uint8Array(total);
  let pos=0;
  for(const part of [...localParts,...centralParts,end]){
    out.set(part,pos);
    pos+=part.byteLength;
  }
  return out;
}
