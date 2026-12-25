// Zarya comes alive: the same drawings, bent a little by the graphics card. Her head turns to the pointer, the eyes go first,
// the hair, the braid and the earrings follow; the ring spins on her finger when a key comes back. All numbers are pixels of
// her drawings (1024 × 1536, the head stands on the same place in every pose). Without WebGL 2 or with reduced motion nothing
// starts and the page keeps its pictures.
import { idleLook, keysOnRing, lookAt, spring, SIZE } from './motion.js'

const VERT = `#version 300 es
in vec2 at;out vec2 v;void main(){v=vec2(at.x*.5+.5,.5-at.y*.5);gl_Position=vec4(at,0.,1.);}`

const FRAG = `#version 300 es
precision highp float;in vec2 v;out vec4 o;
uniform sampler2D A,B;uniform float k,T,tilt,ear,sway,glow;uniform vec2 look,end;
const vec2 S=vec2(1024.,1536.);
float g(vec2 p,vec2 c,vec2 r){vec2 d=(p-c)/r;return exp(-dot(d,d));}
vec2 turn(vec2 d,float a){float s=sin(a),c=cos(a);return vec2(c*d.x+s*d.y,-s*d.x+c*d.y)-d;}
vec2 bend(vec2 p,float tip){
  float head=(1.-smoothstep(440.,590.,p.y))*(1.-smoothstep(238.,310.,abs(p.x-515.)));
  vec2 d=turn(p-vec2(515.,530.),tilt)*head;
  d-=look*vec2(5.,3.)*head;
  d-=look*vec2(6.5,4.5)*g(p,vec2(515.,345.),vec2(105.,120.));
  d+=look*vec2(3.5,1.5)*(1.-smoothstep(90.,230.,p.y))*head;
  vec2 q=p+d;
  q-=look*vec2(3.2,1.5)*(g(q,vec2(467.,330.),vec2(9.5,8.))+g(q,vec2(567.,325.),vec2(9.5,8.)));
  vec2 e=vec2(412.,394.);float m=smoothstep(1.,.74,length((q-vec2(411.,427.))/vec2(25.,38.)));q+=turn(q-e,ear)*m;
  e=vec2(628.,388.);m=smoothstep(1.,.74,length((q-vec2(629.,417.))/vec2(23.,41.)));q+=turn(q-e,ear*.85)*m;
  float s=clamp((q.y-520.)/420.,0.,1.);
  m=smoothstep(560.,625.,q.x)*(1.-smoothstep(722.,790.,q.x))*(1.-smoothstep(tip-20.,tip+50.,q.y));
  q.x-=sway*s*sqrt(s)*m+sin(T*1.25-q.y*.007)*4.5*s*m;
  float w=smoothstep(405.,300.,q.x)*smoothstep(285.,380.,q.y)*(1.-smoothstep(540.,570.,q.y))
         +smoothstep(668.,728.,q.x)*smoothstep(290.,350.,q.y)*(1.-smoothstep(470.,540.,q.y));
  q+=vec2(sin(T*1.5+q.y*.021)*5.+sway*.35,sin(T*1.1+q.x*.03)*2.5)*w;
  float chest=g(p,vec2(505.,690.),vec2(150.,110.));q-=vec2((p.x-505.)*.011,-2.2)*chest*(.5+.5*sin(T*.9));
  return q;}
vec4 pick(sampler2D t,vec2 q){vec2 u=q/S;return u.x<0.||u.x>1.||u.y<0.||u.y>1.?vec4(0.):texture(t,u,-.35);}
void main(){vec2 p=v*S;vec4 c=pick(A,bend(p,end.x));if(k>0.)c=mix(c,pick(B,bend(p,end.y)),k);
  c.rgb*=1.+glow*g(p,vec2(512.,175.),vec2(190.,120.));o=vec4(min(c.rgb,vec3(c.a)),c.a);}`

const TIP = { hush: 830 }                     // where the braid goes behind her hand; elsewhere it hangs free
const FADE = 240

function program(gl) {
  const p = gl.createProgram()
  for (const [type, text] of [[gl.VERTEX_SHADER, VERT], [gl.FRAGMENT_SHADER, FRAG]]) {
    const s = gl.createShader(type)
    gl.shaderSource(s, text)
    gl.compileShader(s)
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) console.warn(gl.getShaderInfoLog(s))
    gl.attachShader(p, s)
  }
  gl.linkProgram(p)
  return gl.getProgramParameter(p, gl.LINK_STATUS) ? p : null
}

const picture = (src) => new Promise((yes, no) => {
  const i = new Image()
  i.onload = () => yes(i)
  i.onerror = no
  i.src = src
})

export function wake(root) {
  const body = root.querySelector('.body')
  if (!body || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const make = (name, first) => {
    const c = document.createElement('canvas')
    c.className = name
    c.setAttribute('aria-hidden', 'true')
    if (first) body.prepend(c)
    else body.append(c)
    return c
  }
  const front = make('ring', false)
  const canvas = make('her', true)
  const behind = make('ring', true)
  const gl = canvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false })
  if (!gl) { for (const c of [front, canvas, behind]) c.remove(); return }

  const lids = body.querySelectorAll('.half, .blink')
  const poses = [...body.querySelectorAll('[data-pose]')]
  const imageOf = (el) => (el.tagName === 'IMG' ? el : el.querySelector('img'))
  let at = null
  let textures = {}
  let now = null, next = null, since = 0
  let parts = null                              // the finger without the ring, the key: only for the wink
  let W = 0, H = 0, frame = 0, last = 0, winkAt = 0
  let pointer = null, pointerAt = -1e9
  const look = { x: spring(), y: spring() }
  const ear = spring(), sway = spring(), nod = spring()

  function setup() {
    textures = {}
    const p = program(gl)
    if (!p) return false
    gl.useProgram(p)
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
    const a = gl.getAttribLocation(p, 'at')
    gl.enableVertexAttribArray(a)
    gl.vertexAttribPointer(a, 2, gl.FLOAT, false, 0, 0)
    at = Object.fromEntries(['A', 'B', 'k', 'T', 'tilt', 'ear', 'sway', 'glow', 'look', 'end'].map((n) => [n, gl.getUniformLocation(p, n)]))
    gl.uniform1i(at.A, 0)
    gl.uniform1i(at.B, 1)
    return true
  }

  function texture(name) {
    if (textures[name]) return textures[name]
    const img = imageOf(poses.find((el) => el.dataset.pose === name))
    if (!img?.complete || !img.naturalWidth || (name === 'wink' && !parts)) return null
    let source = img
    if (name === 'wink') {
      source = document.createElement('canvas')
      source.width = SIZE.w
      source.height = SIZE.h
      const c = source.getContext('2d')
      c.drawImage(img, 0, 0)
      c.clearRect(10, 350, 300, 160)
      c.drawImage(parts.finger, 10, 350)
    }
    const t = gl.createTexture()
    gl.activeTexture(gl.TEXTURE2)
    gl.bindTexture(gl.TEXTURE_2D, t)
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    gl.generateMipmap(gl.TEXTURE_2D)
    return (textures[name] = t)
  }

  const wanted = () => poses.find((el) => !el.classList.contains('off'))?.dataset.pose || 'base'

  function ring(t, shown) {
    const angle = keysOnRing((t - winkAt) / 1000)
    for (const [canvasOf, isFront] of [[behind, false], [front, true]]) {
      canvasOf.style.opacity = shown
      if (!shown) continue
      const c = canvasOf.getContext('2d')
      const k = canvasOf.width / SIZE.w
      c.setTransform(1, 0, 0, 1, 0, 0)
      c.clearRect(0, 0, canvasOf.width, canvasOf.height)
      c.setTransform(k, 0, 0, k, 166 * k, (446 + Math.sin(t / 410) * 1.6) * k)
      c.rotate(Math.sin(t / 530) * .05)
      c.imageSmoothingQuality = 'high'
      const keys = [angle.at, angle.at + Math.PI].filter((a) => (Math.sin(a) >= 0) === isFront)
      const hoop = () => {
        c.lineCap = 'butt'
        for (const [width, colour] of [[9.5, '#43201c'], [6.2, '#e0a243'], [2, '#f8d88c']]) {
          c.beginPath()
          c.ellipse(0, 0, 55, 15, 0, isFront ? 0 : Math.PI, isFront ? Math.PI : 2 * Math.PI)
          c.lineWidth = width
          c.strokeStyle = colour
          c.stroke()
        }
      }
      if (isFront) hoop()
      for (const a of keys) {
        const x = Math.cos(a), y = Math.sin(a) * .27
        c.save()
        c.translate(x * 55, y * 55)
        c.rotate(Math.atan2(y + .1, x))
        c.scale(Math.max(.3, Math.hypot(x, y)), x < 0 ? -1 : 1)
        c.drawImage(parts.key, -9, -26)
        c.restore()
      }
      if (!isFront) hoop()
      if (angle.speed > 3) {
        c.globalAlpha = Math.min(1, (angle.speed - 3) / 4) * .8
        c.strokeStyle = '#43201c'
        c.lineWidth = 2.4
        c.lineCap = 'round'
        for (const [r, from] of [[128, isFront ? .35 : Math.PI + .35], [116, isFront ? .5 : Math.PI + .5]]) {
          c.beginPath()
          c.ellipse(0, 0, r, r * .3, 0, from, from + .5)
          c.stroke()
        }
        c.globalAlpha = 1
      }
    }
  }

  function draw(t) {
    frame = 0
    if (document.hidden) return
    const dt = Math.min(.05, Math.max(.001, (t - last) / 1000))
    last = t
    const box = body.getBoundingClientRect()
    const ratio = Math.min(window.devicePixelRatio || 1, 2)
    const w = Math.round(body.offsetWidth * ratio), h = Math.round(body.offsetHeight * ratio)
    if (w !== W || h !== H) {
      W = w
      H = h
      for (const c of [canvas, front, behind]) { c.width = W; c.height = H }
    }
    const name = wanted()
    if (name === 'wink' && !parts) loadParts()
    if (!next && name !== now && texture(name)) {
      if (now) { next = name; since = t } else now = name
      if (name === 'wink') winkAt = t
      if (now && next) nod.push(1.4)
    }
    let k = next ? Math.min(1, (t - since) / FADE) : 0
    if (k >= 1) { now = next; next = null; k = 0 }
    const alive = !!now && !!at && !gl.isContextLost()
    root.classList.toggle('alive', alive)
    if (alive && box.bottom > 0) {
      const aim = pointer && t - pointerAt < 4000 ? lookAt(pointer, box) : idleLook(t / 1000)
      const was = look.x.value
      look.x.to(aim.x, dt, 38, 9)
      look.y.to(aim.y, dt, 38, 9)
      nod.to(0, dt, 60, 7)
      const pull = (look.x.value - was) / dt
      ear.to(Math.sin(t / 900) * .05 - pull * .11, dt, 46, 2.6)
      sway.to(Math.sin(t / 1300) * 3 - pull * 5, dt, 22, 3)
      const l = [look.x.value, look.y.value + nod.value]
      gl.viewport(0, 0, W, H)
      gl.activeTexture(gl.TEXTURE0)
      gl.bindTexture(gl.TEXTURE_2D, textures[now])
      gl.activeTexture(gl.TEXTURE1)
      gl.bindTexture(gl.TEXTURE_2D, textures[next || now])
      gl.uniform1f(at.k, k * k * (3 - 2 * k))
      gl.uniform1f(at.T, (t / 1000) % 6283)
      const tilt = look.x.value * .014 + Math.sin(t / 2100) * .006
      gl.uniform1f(at.tilt, tilt)
      gl.uniform1f(at.ear, .11 * Math.tanh(ear.value / .11))
      gl.uniform1f(at.sway, sway.value)
      gl.uniform1f(at.glow, .12 + .1 * Math.sin(t / 800))
      gl.uniform2f(at.look, l[0], l[1])
      gl.uniform2f(at.end, TIP[now] || 940, TIP[next || now] || 940)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
      // the lids are drawn by the page over the eyes: they go where the eyes went
      const dx = (l[0] * 11.5 + tilt * 200) / SIZE.w * 100, dy = l[1] * 7.5 / SIZE.h * 100
      for (const e of lids) e.style.transform = `translate(${dx.toFixed(3)}%,${dy.toFixed(3)}%)`
      const winks = next === 'wink' ? k : now === 'wink' ? 1 - k : 0
      if (parts) ring(t, winks > .5 ? 1 : 0)
    }
    frame = requestAnimationFrame(draw)
  }

  let asked = false
  function loadParts() {
    if (asked) return
    asked = true
    Promise.all([picture('/assets/wink-finger.webp?v=1'), picture('/assets/wink-key.webp?v=1')])
      .then(([finger, key]) => { parts = { finger, key } }, () => {})
  }

  const start = () => { if (!frame && !document.hidden) { last = performance.now(); frame = requestAnimationFrame(draw) } }
  window.addEventListener('pointermove', (e) => { pointer = { x: e.clientX, y: e.clientY }; pointerAt = performance.now() }, { passive: true })
  window.addEventListener('pointerdown', (e) => { pointer = { x: e.clientX, y: e.clientY }; pointerAt = performance.now() }, { passive: true })
  document.addEventListener('visibilitychange', () => { if (document.hidden) { cancelAnimationFrame(frame); frame = 0 } else start() })
  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); at = null; root.classList.remove('alive') })
  canvas.addEventListener('webglcontextrestored', () => { now = next = null; setup() })
  const words = document.getElementById('says')
  if (words) new MutationObserver(() => nod.push(1.1)).observe(words, { childList: true, characterData: true, subtree: true })
  if (setup()) start()
}
