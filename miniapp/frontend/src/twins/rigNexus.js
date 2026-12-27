// Nexus: his poses, faces and the way his drawing bends. Coordinates are pixels of the 1024×1536 drawing.
import { PARTS, POSES, SHEET } from './art/nexus.js'

export const nexus = {
  name: 'nexus', files: POSES, parts: PARTS, sheet: SHEET,
  // the shared stage of the twins, 1000 units high: he is a little taller, their faces are of one size
  scale: .68, dx: 80, dy: 34,
  ball: { kind: 2, radius: 108, at: { turn: 122, wind: 113, grab: 135, catch: 135, reach: 135, hug: 127 } },
  // where the sun is in each pose; a turned pose is shifted to the common footing
  poses: {
    base: [540, 805], wave: [840, 455], point: [905, 500], back: [835, 430], talk1: [850, 395], talk2: [850, 400], up: [515, 50],
    yawn: [900, 850], scratch: [850, 455], turn: [672, 778], wind: [125, 717], throw: [1120, 395], catch: [790, 799], grab: [786, 804],
    hug: [705, 831], reach: [880, 820],
  },
  // in a lunge he crouches: lifted, so that beside his sister he is not smaller than he is
  rise: { wind: 62, throw: 104, catch: 62, grab: 66, hug: 58, reach: 100 },
  shift: { turn: 60, wind: -36, throw: -60, catch: 100, grab: 101, hug: 10, reach: 140 },
  faces: {
    calm: { m: 'calm' }, smile: {}, bliss: { f: 'bliss' }, listen: { e: 'open', m: 'calm' }, serious: { f: 'serious' }, side: { e: 'side', m: 'calm' },
    sigh: { f: 'sigh' }, frown: { f: 'frown' }, guilty: { f: 'guilty' }, sly: { f: 'sly' }, scared: { f: 'scared' }, yay: { f: 'yay' }, wow: { f: 'wow' },
  },
  drawnFace: ['yawn'],          // the face is part of the pose
  noBlink: { faces: ['bliss'], poses: ['yawn'] },
  lids: (face) => [{ wow: 'lidsW', frown: 'lidsF', sigh: 'lidsF', scared: 'lids2', side: 'lids2' }[face] || 'lids'],
  drapes: Object.fromEntries(['wave', 'back', 'talk1', 'talk2', 'yawn', 'point', 'scratch'].map((p) => [p, `d_${p}`]).concat([['base', 'drape']])),
  stillHead: [], lean: (pose) => (pose === 'point' || pose[0] === 't' ? .35 : 0),
  hands: 'hands',
  light: [.21, .125, .02], dusk: 1,
  wave: { time: 3.1, speed: 8.4, arm: [.12, -.05], wrist: .17 },
  // GLSL: how a point of the drawing moves. `wv` the waving arm, `br` breath, `ang` the head, `push` the body's lean
  skull: '',
  fig: `
    if(wv.x!=0.||wv.y!=0.){float y0=p.y;p=rt(p,vec2(160.,500.),wv.y*(1.-smoothstep(440.,550.,y0)));p=rt(p,vec2(110.,705.),wv.x*(1.-smoothstep(550.,712.,y0)));}
    float inx=smoothstep(298.,314.,p.x)*smoothstep(745.,715.,p.x);
    float h=exp(-pow((p.x-570.)/190.,2.)-pow((p.y-865.)/125.,2.));p.y+=dip*h;
    float s=smoothstep(1100.,880.,p.y);p.x+=(p.x-520.)*.007*br*smoothstep(560.,700.,p.y)*s;p.y-=br*4.5*s;
    float r=length(p-vec2(525.,370.));float q=smoothstep(122.,225.,r)*smoothstep(478.,405.,p.y)*inx;q*=mix(1.,smoothstep(520.,410.,p.x),prof);
    p.x+=hair*q*(sin(t*1.5+p.y*.018+p.x*.012)*4.5+2.*sin(t*2.7+p.x*.03));p.y+=hair*q*2.5*sin(t*1.9+p.x*.02);
    p=rt(p,vec2(530.,560.),smoothstep(605.,500.,p.y)*inx*ang*(1.-prof));
    p.x+=push*(1400.-p.y)*.02;`,
  cloud: 'float e=(p.x-505.)/380.;p.y+=am*(sin(t*.8+e*2.2)*5.*abs(e)-br*3.);p.x+=am*sin(t*.6+p.y*.02)*3.*abs(e);p.x+=push*(1400.-p.y)*.02;',
  axis: 500, breath: 1.55,
}
