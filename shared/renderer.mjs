import { computePanelGeometry } from './panel-geometry.mjs';
import { panelRect, panelLayers, staticEffect } from './model.mjs';
import { balloonPaddingRatio, buildBalloonGeometry, computeBalloonStrokeWidth, normalizeBalloonShape, populateBalloonSVG, resolveTailStyle } from './balloon-svg.mjs';

const NS='http://www.w3.org/2000/svg';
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
  const rect=canvas.getBoundingClientRect();if(rect.width<1||rect.height<1)return;
  const ratio=Math.min(devicePixelRatio||1,3);
  canvas.width=Math.ceil(rect.width*ratio);canvas.height=Math.ceil(rect.height*ratio);
  const ctx=canvas.getContext('2d');ctx.scale(ratio,ratio);ctx.fillStyle='#1e2023';ctx.textAlign='center';ctx.textBaseline='middle';
  const W=rect.width,H=rect.height,padding=Math.min(W,H)*(opts.paddingRatio??.12);
  const halo=Boolean(opts.halo);
  const paintText=(value,tx,ty)=>{
    if(halo){ctx.strokeStyle='rgba(255,254,250,.94)';ctx.lineWidth=Math.max(2,size*.24);ctx.lineJoin='round';ctx.strokeText(value,tx,ty);}
    ctx.fillText(value,tx,ty);
  };
  const tokens=textTokens(text);let size=Math.min(style.font_size,W*.3,H*.23),columns,lines;
  const family=style.font_family==='sans-serif'?'"Yu Gothic", "Noto Sans CJK JP", sans-serif':'"Yu Mincho", "Noto Serif CJK JP", serif';
  for(;size>=7;size-=.5) {
    ctx.font=`${size}px ${family}`;
    if(direction==='vertical') {
      columns=verticalColumns(tokens,Math.max(1,Math.floor((H-padding*2)/size)));
      if(columns.length*size*style.line_height<=W-padding*2)break;
    } else {
      lines=horizontalLines(ctx,tokens.map(t=>t.text).join(''),W-padding*2);
      if(lines.length*size*style.line_height<=H-padding*2)break;
    }
  }
  size=Math.max(7,size);ctx.font=`${size}px ${family}`;
  if(direction==='vertical') {
    columns=verticalColumns(tokens,Math.max(1,Math.floor((H-padding*2)/size)));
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
          ctx.save();ctx.font=`${size*.42}px ${family}`;
          const span=[...token.text].length*size,step=Math.min(size*.5,span/[...token.ruby].length);
          let ry=tokenStart-size/2+(span-step*([...token.ruby].length-1))/2;
          for(const ruby of token.ruby){paintText(VERTICAL[ruby]??ruby,x+size*.68,ry);ry+=step;}
          ctx.restore();
        }
      }
      x-=size*style.line_height;
    }
  } else {
    lines=horizontalLines(ctx,tokens.map(t=>t.text).join(''),W-padding*2);
    const start=H/2-(lines.length-1)*size*style.line_height/2;
    lines.forEach((line,i)=>paintText(line,W/2,start+i*size*style.line_height));
  }
  canvas.dataset.fontSize=size;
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
function draggable(el,parent,start,onMove,applyStyle,onDragState) {
  el.addEventListener('pointerdown',event=>{
    if(event.button!==0)return;event.stopPropagation();el.setPointerCapture(event.pointerId);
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
        onMove(value);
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
  const geometry=page.composition===undefined?null:computePanelGeometry(page.composition,master.page_size,page.panels.map(panel=>panel.id));
  const transcript=geometry?node('div','composition-transcript'):null;
  if(geometry)section.classList.add('manga-composition');
  const canvases=[],balloonEntries=[];
  const dialogueLayer=node('div','manga-dialogue-layer');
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
      label.textContent=`背景 · ${panel.background.type}`;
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
      if(options.showNameDirections)background.append(direction);
    } else if(panel.background.type==='image') {
      const img=node('img');img.src=panel.background.file??stages.background?.file??'';img.alt='';img.draggable=false;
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
    const characterNodes=[];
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
      character.style.left=`${transform.x*100}%`;character.style.top=`${transform.y*100}%`;character.style.width=`${transform.scale*46}%`;character.style.transform=`translateX(-50%) scaleX(${transform.flip?-1:1})`;
      if(transform.z!==undefined&&transform.z!==0)character.style.zIndex=transform.z;
      if(options.onCharacterMove)draggable(character,figure,{x:transform.x,y:transform.y},v=>options.onCharacterMove(panel.id,layer.id,v));
      if(onSelectElement){
        character.addEventListener('click',e=>{
          e.stopPropagation();
          onSelectElement({type:'character',id:layer.id,panelId:panel.id},e);
        });
      }
      characterNodes.push(character);
    }
    const isAnyEffectActive=activeItem?.type==='effect'&&activeItem?.panelId===panel.id;
    const effect=node('div',`panel-effects effect-${staticEffect(panel)}${isAnyEffectActive?' active-scope':''}`);effect.dataset.layer='effects';effect.append(effectsSVG(panel.effects));
    if(composite&&!options.nameMode)figure.append(background);else figure.append(background,...characterNodes,effect);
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
      balloonEntries.push({balloon,shapeNode,dialogue,strokeLogical,curW:logicalW,curH:logicalH});
      const canvas=node('canvas','dialogue-canvas');canvas.setAttribute('aria-hidden','true');canvas.dataset.layer='text';balloon.append(canvas);
      const locale=options.locale??'ja',text=dialogueText(master,dialogue,locale),mode=locale==='ja'||locale.startsWith('zh')?dialogue.direction:'horizontal';
      canvases.push([canvas,text,master.style.text,mode,{paddingRatio:balloonPaddingRatio(box.shape),halo:normalizeBalloonShape(box.shape)==='none'}]);
      const p=node('p','dialogue');p.dataset.speaker=dialogue.speaker;p.lang=locale;
      p.textContent=`${master.characters.find(c=>c.id===dialogue.speaker)?.name??dialogue.speaker}：${text}`;caption.append(p);
      if(options.onBalloonMove)draggable(balloon,dialogueGroup,{x:box.x,y:box.y},v=>options.onBalloonMove(panel.id,dialogue.id,{x:Math.max(-2,Math.min(2,Math.round(v.x*100)/100)),y:Math.max(-2,Math.min(2,Math.round(v.y*100)/100))}));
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
      if(!options.nameMode&&sfx.image&&sfxLocale==='ja'){const image=node('img');image.src=sfx.image;image.alt=sfxText;image.draggable=false;item.append(image);}else{const label=node('span');label.textContent=sfxText;item.append(label);}
      if(options.onSfxMove)draggable(item,dialogueGroup,{x:sfx.x,y:sfx.y},v=>options.onSfxMove(panel.id,sfx.id,{x:Math.max(-2,Math.min(2,Math.round(v.x*100)/100)),y:Math.max(-2,Math.min(2,Math.round(v.y*100)/100))}));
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
      figure.style.clipPath='polygon('+shape.localPoints.map(([x,y])=>x*100+'% '+y*100+'%').join(',')+')';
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
  let destroyed=false;
  const redraw=()=>{
    if(destroyed)return;
    const secRect=section.getBoundingClientRect();
    if(secRect.width>1){
      const pageScale=secRect.width/width;
      for(const entry of balloonEntries){
        const bRect=entry.balloon.getBoundingClientRect();
        if(bRect.width<1||bRect.height<1)continue;
        const actualW=Math.max(12,bRect.width/pageScale),actualH=Math.max(12,bRect.height/pageScale);
        if(Math.abs(actualW-entry.curW)/entry.curW>0.015||Math.abs(actualH-entry.curH)/entry.curH>0.015){
          entry.curW=actualW;entry.curH=actualH;
          renderBalloonShapeSVG(entry.shapeNode,entry.dialogue,actualW,actualH,entry.strokeLogical);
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
