import { deflateSync } from 'node:zlib';

export function crc32(bytes) {
  let crc = 0xffffffff;
  for (const byte of bytes) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
  }
  return (crc ^ 0xffffffff) >>> 0;
}
function chunk(type, data) {
  const tag = Buffer.from(type);
  const size = Buffer.alloc(4); size.writeUInt32BE(data.length);
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(Buffer.concat([tag, data])));
  return Buffer.concat([size, tag, data, crc]);
}
export function encodePNG(width, height, pixels) {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width); header.writeUInt32BE(height, 4); header[8] = 8; header[9] = 6;
  const rows = Buffer.alloc(height * (width * 4 + 1));
  for (let y = 0; y < height; y++) Buffer.from(pixels.buffer, pixels.byteOffset + y * width * 4, width * 4).copy(rows, y * (width * 4 + 1) + 1);
  return Buffer.concat([Buffer.from([137,80,78,71,13,10,26,10]), chunk('IHDR', header), chunk('IDAT', deflateSync(rows)), chunk('IEND', Buffer.alloc(0))]);
}
export function inspectPNG(bytes, requireAlpha=true) {
  if (bytes.length < 33 || !bytes.subarray(0, 8).equals(Buffer.from([137,80,78,71,13,10,26,10]))) throw new Error('PNG形式の画像が必要です');
  const width = bytes.readUInt32BE(16), height = bytes.readUInt32BE(20), color = bytes[25];
  if (!width || !height || width > 12000 || height > 12000) throw new Error('画像サイズは1〜12000pxにしてください');
  if (requireAlpha && color !== 6 && color !== 4) throw new Error('アルファチャンネル付きのPNGを書き出してください');
  return { width, height, color };
}

// A deterministic, original line-art fixture. This is deliberately a demo adapter,
// never presented as diffusion or SAM output.
export function demoCut(panel, stage = 'segment') {
  const w = 480, h = 640, pixels = new Uint8Array(w * h * 4);
  const ink = [30,32,35,255], white = [249,248,243,255], shade = [210,210,207,255];
  const weight = Math.max(1, panel.line.width * 2);
  function dot(x,y,color,r=1) {
    for(let yy=Math.max(0,Math.floor(y-r)); yy<=Math.min(h-1,Math.ceil(y+r)); yy++)
      for(let xx=Math.max(0,Math.floor(x-r)); xx<=Math.min(w-1,Math.ceil(x+r)); xx++)
        if((xx-x)**2+(yy-y)**2<=r*r) pixels.set(color,(yy*w+xx)*4);
  }
  function line(x1,y1,x2,y2,color=ink,r=weight/2) {
    const n=Math.ceil(Math.hypot(x2-x1,y2-y1)*1.5);
    for(let i=0;i<=n;i++)dot(x1+(x2-x1)*i/Math.max(n,1),y1+(y2-y1)*i/Math.max(n,1),color,r);
  }
  function poly(points,fill,stroke=true) {
    for(let y=Math.max(0,Math.floor(Math.min(...points.map(p=>p[1]))));y<Math.min(h,Math.ceil(Math.max(...points.map(p=>p[1]))));y++) {
      const xs=[];
      for(let i=0,j=points.length-1;i<points.length;j=i++) {
        const a=points[j],b=points[i]; if((a[1]>y)!==(b[1]>y))xs.push(a[0]+(y-a[1])*(b[0]-a[0])/(b[1]-a[1]));
      }
      xs.sort((a,b)=>a-b);
      for(let i=0;i<xs.length;i+=2)for(let x=Math.max(0,Math.ceil(xs[i]));x<Math.min(w,xs[i+1]);x++)pixels.set(fill,(y*w+x)*4);
    }
    if(stroke) for(let i=0;i<points.length;i++)line(...points[i],...points[(i+1)%points.length]);
  }
  function ellipse(cx,cy,rx,ry,fill,stroke=true) {
    const points=Array.from({length:100},(_,i)=>[cx+Math.cos(i*Math.PI/50)*rx,cy+Math.sin(i*Math.PI/50)*ry]);poly(points,fill,stroke);
  }
  const male=panel.visual.character==='ren';
  // Jacket, shirt and neck.
  poly([[105,640],[112,429],[186,389],[290,389],[369,437],[399,640]],shade);
  poly([[184,386],[295,387],[309,461],[268,640],[209,640],[170,453]],white);
  poly([[211,331],[278,331],[282,411],[245,443],[209,409]],white);
  poly([[183,385],[209,411],[246,445],[205,501],[171,443]],white);
  poly([[292,385],[282,411],[246,445],[282,501],[320,443]],white);
  poly([[237,443],[254,443],[263,469],[251,589],[228,586],[231,469]],ink);
  line(146,467,156,639);line(336,473,352,639);line(119,527,155,550);line(339,558,389,533);
  if(!male) {
    poly([[136,192],[132,433],[170,442],[184,334],[182,190]],ink);
    poly([[290,185],[335,202],[351,445],[306,424],[295,314]],ink);
  }
  ellipse(174,257,18,31,white);ellipse(306,257,18,31,white);
  poly([[176,164],[210,142],[278,145],[305,176],[305,276],[286,325],[245,356],[202,332],[180,290]],white);
  if(male) {
    poly([[166,244],[143,188],[154,139],[185,95],[240,86],[263,70],[279,94],[318,105],[342,146],[331,221],[307,258],[299,184],[277,197],[264,158],[232,184],[209,155],[185,194],[180,253]],ink);
    line(160,170,191,132,shade,1);line(187,153,221,119,shade,1);line(220,150,250,112,shade,1);line(279,131,307,153,shade,1);
  } else {
    poly([[163,261],[144,214],[147,158],[176,117],[221,96],[270,99],[310,119],[334,166],[333,240],[307,274],[300,185],[269,187],[263,148],[248,191],[216,183],[211,147],[194,197],[179,200],[177,269]],ink);
    line(164,167,190,134,shade,1);line(181,181,205,124,shade,1);line(222,171,231,120,shade,1);line(281,173,274,121,shade,1);line(310,214,316,164,shade,1);
    line(151,297,152,397,shade,1);line(328,291,335,408,shade,1);
  }
  const surprised=panel.visual.expression==='surprised';
  const hesitate=panel.visual.expression==='hesitate';
  line(191,224,223,219);line(268,219,295,224);
  if(surprised) {
    ellipse(211,249,17,21,white);ellipse(278,249,17,21,white);ellipse(212,250,5,10,ink);ellipse(278,250,5,10,ink);ellipse(245,312,7,10,white);
  } else {
    line(190,247,224,243,ink,2);line(267,243,298,247,ink,2);
    ellipse(212,252,7,12,ink);ellipse(279,252,7,12,ink);
    line(194,261,221,263,ink,0.7);line(267,263,293,261,ink,0.7);
    line(230,314,252,hesitate?310:314,ink,1);
    if(!male&&!hesitate)line(231,315,242,321,ink,1);
  }
  line(245,262,239,286,ink,0.8);line(239,286,247,291,ink,0.8);
  if(!male)for(let i=0;i<4;i++){line(194+i*6,284,191+i*6,292,ink,0.6);line(271+i*6,284,268+i*6,292,ink,0.6);}
  for(let y=445;y<h;y+=7)for(let x=117;x<393;x+=7){const p=(y*w+x)*4;if(pixels[p]===210)dot(x,y,ink,0.6);}
  if(stage==='raw') {
    for(let i=0;i<pixels.length;i+=4)if(!pixels[i+3])pixels.set([235,230,221,255],i);
  }
  const mask=new Uint8Array(pixels.length);
  for(let i=0;i<pixels.length;i+=4)mask.set([pixels[i+3],pixels[i+3],pixels[i+3],255],i);
  return { image:encodePNG(w,h,pixels), mask:encodePNG(w,h,mask), width:w,height:h };
}
