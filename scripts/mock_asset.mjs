import { writeFile } from 'node:fs/promises';
import { basename, dirname, join } from 'node:path';
import { demoCut, encodePNG } from '../server/png.mjs';
let source='';for await(const part of process.stdin)source+=part;
const panel=JSON.parse(source),[file,stage]=process.argv.slice(2);
if(stage==='background') {
  const w=800,h=480,pixels=new Uint8Array(w*h*4);
  for(let y=0;y<h;y++)for(let x=0;x<w;x++) {
    let color=245;
    if(panel.background.type==='school') {
      color=x<570&&y<330?237:249;
      if((x>80&&x<550&&y>34&&y<300))color=253;
      if((x>80&&x<550&&y>34&&y<300)&&(x%155<4||y%130<4))color=122;
      if(y>330)color=222;
      if(y===330||y===335)color=100;
    } else if(panel.background.type==='tone')color=((x%6)**2+(y%6)**2<2)?130:237;
    else if(panel.background.type==='night')color=38+Math.floor(y/h*45);
    else if(panel.background.type==='gradient')color=Math.round(224+31*y/h);
    pixels.set([color,color,color,255],(y*w+x)*4);
  }
  await writeFile(file,encodePNG(w,h,pixels));
  console.log(JSON.stringify({file:'/assets/'+basename(file),width:w,height:h}));
} else {
  const cut=demoCut(panel,stage),maskFile=join(dirname(file),basename(file,'.png')+'_mask.png');
  await writeFile(file,cut.image);await writeFile(maskFile,cut.mask);
  console.log(JSON.stringify({file:'/assets/'+basename(file),mask:'/assets/'+basename(maskFile),width:cut.width,height:cut.height}));
}
