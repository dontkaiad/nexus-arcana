// Zarya comes alive: the same drawings, bent a little by the graphics card. Her face, head and jacket stay still; the locks,
// the braid and the earrings move in the wind, and when a key comes back the ring runs round her finger and hangs. All numbers
// are pixels of her drawings (1024 × 1536, the head stands on the same place in every pose). Without WebGL 2 or with reduced
// motion nothing starts and the page keeps its pictures. She blinks by the page itself (index.html).
import { flick, turnRing, SIZE } from './motion.js'

const VERT = `#version 300 es
in vec2 at;out vec2 v;void main(){v=vec2(at.x*.5+.5,.5-at.y*.5);gl_Position=vec4(at,0.,1.);}`

const FRAG = `#version 300 es
precision highp float;in vec2 v;out vec4 o;
uniform sampler2D A,B,Ha,Hb;uniform float k,T,ear,sway,glow;uniform vec2 end;
const vec2 S=vec2(1024.,1536.);
float g(vec2 p,vec2 c,vec2 r){vec2 d=(p-c)/r;return exp(-dot(d,d));}
vec2 turn(vec2 d,float a){float s=sin(a),c=cos(a);return vec2(c*d.x+s*d.y,-s*d.x+c*d.y)-d;}
vec2 bend(vec2 p){
  vec2 q=p;
  vec2 e=vec2(412.,394.);float m=smoothstep(1.,.74,length((q-vec2(411.,427.))/vec2(25.,38.)));q+=turn(q-e,ear)*m;
  e=vec2(628.,388.);m=smoothstep(1.,.74,length((q-vec2(629.,417.))/vec2(23.,41.)));q+=turn(q-e,ear*.85)*m;
  // the loose locks: nothing at the root, most at the tip, a wave that runs down them, now stronger, now weaker
  float w=smoothstep(405.,285.,q.x)*smoothstep(222.,256.,q.x)*smoothstep(285.,400.,q.y)*(1.-smoothstep(536.,556.,q.y))
         +smoothstep(655.,735.,q.x)*(1.-smoothstep(790.,820.,q.x))*smoothstep(285.,360.,q.y)*(1.-smoothstep(450.,510.,q.y));
  float gust=.7+.3*sin(T*.41);
  q+=vec2((sin(T*1.35-q.y*.02+q.x*.012)*8.+sin(T*2.2-q.y*.034)*3.)*gust+sway*.4,sin(T*1.1+q.x*.03)*3.*gust)*w;
  float chest=g(p,vec2(505.,690.),vec2(150.,110.));q-=vec2((p.x-505.)*.011,-2.2)*chest*(.5+.5*sin(T*1.1));
  return q;}
// the braid is a layer of its own: the jacket behind it is painted in and stays where it is
vec2 braid(vec2 p,float tip){vec2 q=p;float s=clamp((q.y-545.)/395.,0.,1.);
  q.x-=(sway*s*sqrt(s)-sin(T*.9-q.y*.007)*3.5*s)*(1.-smoothstep(tip-90.,tip+30.,q.y));return q;}
vec4 pick(sampler2D t,vec2 q){vec2 u=q/S;return u.x<0.||u.x>1.||u.y<0.||u.y>1.?vec4(0.):texture(t,u,-.35);}
vec4 lay(sampler2D body,sampler2D hair,vec2 p,float tip){vec4 c=pick(body,bend(p));vec2 u=(braid(p,tip)-vec2(560.,530.))/vec2(200.,430.);
  if(u.x>0.&&u.x<1.&&u.y>0.&&u.y<1.){vec4 h=texture(hair,u,-.35);c=h+c*(1.-h.a);}return c;}
void main(){vec2 p=v*S;vec4 c=lay(A,Ha,p,end.x);if(k>0.)c=mix(c,lay(B,Hb,p,end.y),k);
  c.rgb*=1.+glow*g(p,vec2(512.,175.),vec2(190.,120.));o=vec4(min(c.rgb,vec3(c.a)),c.a);}`

const TIP = { hush: 790 }                     // where the braid goes behind her hand; elsewhere it hangs free
const BRAID = { x: 560, y: 530, w: 200, h: 430 }   // where both lie on the drawing
const sheet = (w, h) => Object.assign(document.createElement('canvas'), { width: w, height: h })
const FADE = 320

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

  const poses = [...body.querySelectorAll('[data-pose]')]
  const imageOf = (el) => (el.tagName === 'IMG' ? el : el.querySelector('img'))
  let at = null
  let textures = {}
  const hair = {}                               // per pose: the jacket without the braid and the braid itself, side by side
  let now = null, next = null, since = 0
  let parts = null                              // the finger without the ring, the key: only for the wink
  let W = 0, H = 0, frame = 0, last = 0
  let spin = flick()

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
    at = Object.fromEntries(['A', 'B', 'Ha', 'Hb', 'k', 'T', 'ear', 'sway', 'glow', 'end'].map((n) => [n, gl.getUniformLocation(p, n)]))
    gl.uniform1i(at.A, 0)
    gl.uniform1i(at.B, 1)
    gl.uniform1i(at.Ha, 2)
    gl.uniform1i(at.Hb, 3)
    return true
  }

  function texture(name) {
    if (textures[name]) return textures[name]
    const img = imageOf(poses.find((el) => el.dataset.pose === name))
    if (!img?.complete || !img.naturalWidth || (name === 'wink' && !parts)) return null
    if (!(name in hair)) {
      hair[name] = null
      picture(`/assets/braid-${{ base: 'keys', friend: 'none' }[name] || name}.webp?v=5`).then((i) => { hair[name] = i }, () => { hair[name] = false })
    }
    if (hair[name] === null) return null
    const body = sheet(SIZE.w, SIZE.h)
    const c = body.getContext('2d')
    c.drawImage(img, 0, 0)
    if (name === 'wink') {
      c.clearRect(10, 350, 300, 160)
      c.drawImage(parts.finger, 10, 350)
    }
    const braid = sheet(BRAID.w, BRAID.h)
    if (hair[name]) {
      c.clearRect(BRAID.x, BRAID.y, BRAID.w, BRAID.h)
      c.drawImage(hair[name], 0, 0, BRAID.w, BRAID.h, BRAID.x, BRAID.y, BRAID.w, BRAID.h)
      braid.getContext('2d').drawImage(hair[name], -BRAID.w, 0)
    }
    return (textures[name] = [upload(body), upload(braid)])
  }

  function upload(source) {
    const t = gl.createTexture()
    gl.activeTexture(gl.TEXTURE4)
    gl.bindTexture(gl.TEXTURE_2D, t)
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
    gl.generateMipmap(gl.TEXTURE_2D)
    return t
  }

  const wanted = () => poses.find((el) => !el.classList.contains('off'))?.dataset.pose || 'base'

  function ring(dt, t, shown) {
    if (shown) turnRing(spin, dt)
    const { at: a, speed, lift } = spin
    const rest = 1 - lift
    const flat = .28 + .24 * rest                     // the ring leans towards us as it sinks
    const low = Math.sqrt(1 - lift * lift)
    // the finger touches the ring from inside, on the side away from the keys
    const cx = 166 + 33 * Math.cos(a), cy = 440 + 34 * rest + 33 * flat * Math.sin(a)
    for (const [canvasOf, isFront] of [[behind, false], [front, true]]) {
      canvasOf.style.opacity = shown
      if (!shown) continue
      const c = canvasOf.getContext('2d')
      const k = canvasOf.width / SIZE.w
      c.setTransform(1, 0, 0, 1, 0, 0)
      c.clearRect(0, 0, canvasOf.width, canvasOf.height)
      c.setTransform(k, 0, 0, k, cx * k, cy * k)
      c.imageSmoothingQuality = 'high'
      const hoop = () => {
        for (const [width, colour] of [[9.5, '#43201c'], [6.2, '#e0a243'], [2, '#f8d88c']]) {
          c.beginPath()
          c.ellipse(0, 0, 55, 55 * flat, 0, isFront ? 0 : Math.PI - .06, isFront ? Math.PI : 2 * Math.PI + .06)   // no gap between the halves
          c.lineWidth = width
          c.strokeStyle = colour
          c.stroke()
        }
      }
      const keys = () => {
        if ((Math.sin(a) >= 0) !== isFront) return
        // a blurred trail while it is fast, then the two keys themselves
        const trail = Math.min(3, Math.floor(Math.abs(speed) / 4))
        for (let n = trail; n >= 0; n--) for (const side of [-1, 1]) {
          const b = a + side * .2 - Math.sign(speed) * n * .17
          const swing = side * (.1 + .06 * rest) + Math.sin(t / 700 + side) * .035 * rest - speed * .03 * rest
          const x = Math.cos(b) * lift + Math.sin(swing) * low, y = Math.sin(b) * flat * lift + Math.cos(swing) * low
          c.save()
          c.globalAlpha = n ? .3 / n : 1
          c.translate(Math.cos(b) * 55, Math.sin(b) * 55 * flat)
          c.rotate(Math.atan2(y, x))
          c.scale(Math.max(.34, Math.min(1, Math.hypot(x, y))), 1)
          c.drawImage(parts.key, 0, side < 0 ? 0 : 31, 90, 31, -10, -15, 90, 31)
          c.restore()
        }
      }
      if (isFront) { hoop(); keys() } else { keys(); hoop() }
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
      if (name === 'wink') spin = flick()
    }
    let k = next ? Math.min(1, (t - since) / FADE) : 0
    if (k >= 1) { now = next; next = null; k = 0 }
    const alive = !!now && !!at && !gl.isContextLost()
    root.classList.toggle('alive', alive)
    if (alive && box.bottom > 0) {
      gl.viewport(0, 0, W, H)
      const [a, b] = [textures[now], textures[next || now]]
      ;[a[0], b[0], a[1], b[1]].forEach((t, i) => { gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(gl.TEXTURE_2D, t) })
      gl.uniform1f(at.k, k * k * (3 - 2 * k))
      gl.uniform1f(at.T, (t / 1000) % 6283)
      gl.uniform1f(at.ear, Math.sin(t / 1150) * .05 + Math.sin(t / 730) * .02)
      gl.uniform1f(at.sway, Math.sin(t / 1700) * 4 + Math.sin(t / 2700) * 2)
      gl.uniform1f(at.glow, .12 + .1 * Math.sin(t / 800))
      gl.uniform2f(at.end, TIP[now] || 1200, TIP[next || now] || 1200)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
      const winks = next === 'wink' ? k : now === 'wink' ? 1 - k : 0
      if (parts) ring(dt, t, winks > .5 ? 1 : 0)
    }
    frame = requestAnimationFrame(draw)
  }

  let asked = false
  function loadParts() {
    if (asked) return
    asked = true
    Promise.all([picture('/assets/wink-finger.webp?v=2'), picture('/assets/wink-key.webp?v=2')])
      .then(([finger, key]) => { parts = { finger, key } }, () => {})
  }

  const start = () => { if (!frame && !document.hidden) { last = performance.now(); frame = requestAnimationFrame(draw) } }
  document.addEventListener('visibilitychange', () => { if (document.hidden) { cancelAnimationFrame(frame); frame = 0 } else start() })
  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); at = null; root.classList.remove('alive') })
  canvas.addEventListener('webglcontextrestored', () => { now = next = null; setup() })
  if (setup()) start()
}
