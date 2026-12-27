// Arcana: her poses, faces and the way her drawing bends. Coordinates are pixels of the 1024×1536 drawing.
import { PARTS, POSES, SHEET, WRISTS } from './art/arcana.js'

const shift = { half: 16, cards: 16, catch: -150, grab: -150, hug: -132, release: -150 }
const skull = { half: [500, 400], cards: [500, 400], catch: [650, 390], grab: [630, 400], hug: [625, 430], release: [650, 390] }
for (const k in skull) skull[k] = [skull[k][0] + shift[k], skull[k][1]]

export const arcana = {
  name: 'arcana', files: POSES, parts: PARTS, sheet: SHEET, wrists: WRISTS,
  scale: .615, dx: 331, dy: 56,
  ball: { kind: 4, radius: 122, at: { grab: 121, half: 116, hug: 124 } },
  poses: {
    base: [450, 802], fold: [815, 625], lock: [40, 800], point: [105, 672], hush: [815, 625], yawn0: [815, 625], yawn: [815, 625], wave: [815, 625],
    cards: [815, 600], half: [448, 822], catch: [60, 400], grab: [170, 755], hug: [503, 807], release: [70, 215],
  },
  rise: {}, shift, skullAt: skull,        // in a turned pose the hair moves away from the skull only
  faces: {
    calm: {}, you: { f: 'you' }, closed: { f: 'closed' }, side: { f: 'side' }, serious: { f: 'serious' }, irony: { f: 'irony' }, care: { f: 'care' },
    laugh: { f: 'laugh' }, roll: { f: 'roll' },
  },
  drawnFace: ['lock', 'point', 'hush', 'yawn0', 'yawn', 'wave', 'cards'],
  noBlink: { faces: ['closed', 'laugh'], poses: ['yawn0', 'yawn', 'cards'] },
  lids: () => ['lidsL', 'lidsR'],
  drapes: Object.fromEntries(['base', 'fold', 'lock', 'point', 'hush', 'yawn', 'yawn0', 'wave'].map((p) => [p, `d_${p}`])),
  stillHead: ['lock', 'hush', 'yawn0', 'yawn', 'cards'],     // the hand is at the face
  lean: () => 0,
  hands: 'baseH',
  charms: ['moon', 'star', 'cloudlet', 'drop', 'flower'],
  light: [.13, .17, .27], dusk: .42,
  wave: { time: 3.3, speed: 4.4, arm: [.06, 0], wrist: .10 },
  skull: 'uniform vec2 hc;',
  fig: `
    if(wv.x!=0.||wv.y!=0.){float y0=p.y;p=rt(p,vec2(163.,757.),wv.y*(1.-smoothstep(700.,805.,y0)));p=rt(p,vec2(232.,955.),wv.x*(1.-smoothstep(790.,960.,y0)));}
    float inx=smoothstep(196.,214.,p.x)*smoothstep(735.,705.,p.x);
    float h=exp(-pow((p.x-440.)/190.,2.)-pow((p.y-860.)/125.,2.));p.y+=dip*h;
    float s=smoothstep(1100.,880.,p.y);p.x+=(p.x-484.)*.006*br*smoothstep(570.,700.,p.y)*s;p.y-=br*4.*s;
    float r=length(p-vec2(470.,400.));float q=smoothstep(160.,250.,r)*smoothstep(570.,470.,p.y)*inx;
    if(prof>.5)q=smoothstep(140.,245.,length(p-hc))*smoothstep(-10.,110.,p.x-hc.x)*(1.-smoothstep(480.,585.,p.y));
    p.x+=hair*q*(sin(t*1.2+p.y*.018+p.x*.012)*4.+1.8*sin(t*2.3+p.x*.03));p.y+=hair*q*2.2*sin(t*1.5+p.x*.02);
    p=rt(p,vec2(484.,575.),smoothstep(610.,520.,p.y)*inx*ang*(1.-prof));
    p.x+=push*(1400.-p.y)*.02;`,
  cloud: 'float e=(p.x-500.)/390.;p.y+=am*(sin(t*.65+e*2.2)*6.*abs(e)-br*3.);p.x+=am*sin(t*.5+p.y*.02)*4.*abs(e);p.x+=push*(1400.-p.y)*.02;',
  axis: 484, breath: 1.55,
}
