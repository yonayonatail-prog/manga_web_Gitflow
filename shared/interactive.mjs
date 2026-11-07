// Interactive rendering is deliberately isolated from the static renderer.
// PixiJS is fetched only after the reader explicitly starts motion preview.
const PIXI_URL='https://cdn.jsdelivr.net/npm/pixi.js@8.13.2/dist/pixi.min.mjs';

const keyframes={
  zoom_in:[{scale:1},{scale:1.08}],zoom_out:[{scale:1.08},{scale:1}],
  pan_lr:[{translate:'-2% 0'},{translate:'2% 0'}],shake:[{translate:'0 0'},{translate:'-1% .5%'},{translate:'1% -.5%'},{translate:'0 0'}],
  breathing:[{scale:1},{scale:1.025},{scale:1}],sway:[{rotate:'-.7deg'},{rotate:'.7deg'},{rotate:'-.7deg'}],
  fade_in:[{opacity:0},{opacity:1}],slide_in:[{opacity:0,translate:'-8% 0'},{opacity:1,translate:'0 0'}]
};

function animateMotion(panel,motion,animations) {
  const targets=motion.target==='camera'
    ?panel.querySelectorAll(':scope > .panel-background,:scope > .panel-character,:scope > .panel-effects')
    :panel.querySelectorAll(`[data-layer-id="${CSS.escape(motion.target)}"]`);
  for(const target of targets)animations.push(target.animate(keyframes[motion.preset],{duration:motion.duration,easing:motion.preset==='shake'?'steps(4,end)':'ease-in-out',iterations:motion.loop?Infinity:1,fill:'both',direction:['breathing','sway','pan_lr'].includes(motion.preset)?'alternate':'normal'}));
}

function fallbackParticles(host,preset,intensity,cleanups) {
  const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d'),count=Math.round(12+intensity*35),particles=Array.from({length:count},()=>({x:Math.random(),y:Math.random(),r:1+Math.random()*2,v:.00015+Math.random()*.00035,phase:Math.random()*6.28}));
  host.append(canvas);let frame=0,active=true;
  const draw=time=>{if(!active)return;const rect=host.getBoundingClientRect(),ratio=Math.min(devicePixelRatio||1,2);if(canvas.width!==Math.round(rect.width*ratio)||canvas.height!==Math.round(rect.height*ratio)){canvas.width=Math.round(rect.width*ratio);canvas.height=Math.round(rect.height*ratio);}ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,rect.width,rect.height);for(const p of particles){p.y=(p.y+p.v*16)%1;p.x+=Math.sin(time*.001+p.phase)*.00012;ctx.beginPath();ctx.fillStyle=preset==='spark'?'rgba(255,220,120,.72)':'rgba(220,215,198,.52)';ctx.arc(p.x*rect.width,p.y*rect.height,p.r,0,Math.PI*2);ctx.fill();}frame=requestAnimationFrame(draw);};frame=requestAnimationFrame(draw);cleanups.push(()=>{active=false;cancelAnimationFrame(frame);});
}

async function pixiParticles(host,preset,intensity,cleanups) {
  let PIXI;try{PIXI=await import(PIXI_URL);}catch{return fallbackParticles(host,preset,intensity,cleanups);}
  const app=new PIXI.Application();await app.init({resizeTo:host,backgroundAlpha:0,antialias:true,resolution:Math.min(devicePixelRatio||1,2),autoDensity:true});host.append(app.canvas);
  const particles=Array.from({length:Math.round(12+intensity*35)},()=>{const graphic=new PIXI.Graphics(),radius=1+Math.random()*2,color=preset==='spark'?0xffdf86:0xd8d3c5;if(graphic.circle)graphic.circle(0,0,radius).fill({color,alpha:preset==='spark'?.75:.5});else graphic.beginFill(color,preset==='spark'?.75:.5).drawCircle(0,0,radius).endFill();graphic.x=Math.random()*host.clientWidth;graphic.y=Math.random()*host.clientHeight;graphic.v=.15+Math.random()*.35;app.stage.addChild(graphic);return graphic;});
  app.ticker.add(ticker=>{for(const particle of particles){particle.y+=particle.v*ticker.deltaTime;if(particle.y>host.clientHeight+4){particle.y=-4;particle.x=Math.random()*host.clientWidth;}}});cleanups.push(()=>app.destroy(true,{children:true}));
}

export async function mountInteractive(container,master) {
  const animations=[],cleanups=[],jobs=[];
  for(const page of master.pages)for(const source of page.panels){const panel=container.querySelector(`[data-panel-id="${CSS.escape(source.id)}"]`);if(!panel)continue;for(const motion of source.motion??[])animateMotion(panel,motion,animations);for(const effect of Array.isArray(source.effects)?source.effects:[])if(['dust','spark'].includes(effect.preset)){const host=document.createElement('div');host.className='interactive-particle-layer';panel.append(host);jobs.push(pixiParticles(host,effect.preset,effect.intensity??.5,cleanups));cleanups.push(()=>host.remove());}}
  await Promise.all(jobs);return()=>{for(const animation of animations)animation.cancel();for(const cleanup of cleanups.reverse())cleanup();};
}
