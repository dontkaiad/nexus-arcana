// The drawing of one twin: sprites bent by a vertex shader, the sun or the moon in the hands. Premultiplied alpha, over the page.
const vertex = (rig) => `attribute vec2 a;uniform vec4 b,view,uv;uniform vec3 piv;uniform vec2 wv;${rig.skull}
uniform float t,br,dip,ang,hair,kind,push,am,prof,sq;varying vec2 u,w,tx;
vec2 rt(vec2 p,vec2 o,float k){vec2 d=p-o;return o+vec2(d.x*cos(k)-d.y*sin(k),d.x*sin(k)+d.y*cos(k));}
vec2 fig(vec2 p){${rig.fig}return p;}
void main(){vec2 p=b.xy+a*b.zw;u=a;tx=uv.xy+a*uv.zw;
if(kind<.5)p=fig(p);
else if(kind<1.5){${rig.cloud}}
else if(kind>5.5){float c=cos(piv.z),n=sin(piv.z);p=fig(piv.xy)+vec2(p.x*c-p.y*n,p.x*n+p.y*c);}
if(kind<1.5||kind>5.5)p.x=(p.x-${rig.axis}.)*sq+${rig.axis}.;
w=p;gl_Position=vec4((p*view.xy+view.zw)*vec2(1.,-1.),0.,1.);}`

// kind: 0 a sprite of the figure, 1 the cloud, 2 the sun, 4 the moon, 5 a spark, 6 a charm. rot>90: only the glow of 2 and 4
const FRAGMENT = `precision highp float;varying vec2 u,w,tx;uniform sampler2D s;uniform float kind,al,cut,t,rot,dusk,moon;uniform vec3 sun,lc,fc;
float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
#define H(q) fract(sin(dot(q,vec2(127.1,311.7)))*43758.5)
return mix(mix(H(i),H(i+vec2(1,0)),f.x),mix(H(i+vec2(0,1)),H(i+vec2(1,1)),f.x),f.y);}
vec3 night(vec3 c,float a){return mix(c,c*vec3(.54,.49,.78)+vec3(.02,.015,.06)*a,dusk);}
void main(){vec4 c;
if(kind<1.5){c=texture2D(s,tx);if(cut<1.)c*=smoothstep(cut+.12,cut-.02,u.y);
 float d=length(w-sun.xy);c.rgb=night(c.rgb,c.a);c.rgb+=c.a*lc*exp(-pow(max(d-90.,0.)/150.,1.25))*sun.z;gl_FragColor=c*al;}
else if(kind<2.5){vec2 q=(u-.5)*2.;float r=length(q)*3.2;
 float a=atan(q.y,q.x);float ray=.5+.5*sin(a*9.+t*.3)*sin(a*5.-t*.21);
 float o1=max(r-1.,0.);float g=exp(-o1*1.7)*.33+exp(-o1)*.24*ray*smoothstep(0.,.35,o1);g*=smoothstep(3.2,2.,r);
 vec3 gc=vec3(1.,.82,.42);
 if(rot>90.){gl_FragColor=vec4(gc*g,g*.35)*al;return;}
 float cs=cos(rot),sn=sin(rot);vec2 z=mat2(cs,-sn,sn,cs)*q*3.2;float f=sqrt(max(0.,1.-r*r));
 float m=n(z*2.6+3.)*.55+n(z*6.+9.)*.3+n(z*13.)*.15;
 vec3 b=mix(vec3(1.,.72,.30),vec3(1.,.97,.82),clamp(f*.85+m*.5-.12,0.,1.));
 float k=smoothstep(1.,.975,r);gl_FragColor=vec4(clamp((b-gc*.33)/.8845,0.,1.)*k,k)*al;}
else if(kind<4.5){vec2 q=(u-.5)*2.;float r=length(q)*3.2;
 if(rot>90.){float o=max(r-1.,0.);float g=(exp(-o*1.5)*.36+exp(-o*5.)*.12)*smoothstep(3.2,1.9,r)*mix(.12,1.,smoothstep(.93,1.02,r));gl_FragColor=vec4(vec3(.60,.68,1.)*g,g*.2)*al;return;}
 float f=sqrt(max(0.,1.-r*r));float m=n(q*8.+2.)*.6+n(q*17.+5.)*.4;float cr=smoothstep(.52,.70,n(q*5.6+11.));
 vec3 b=mix(vec3(.62,.64,.84),vec3(.97,.97,1.),clamp(f*.6+m*.55-cr*.34,0.,1.));float k=smoothstep(1.,.975,r);gl_FragColor=vec4(b*k,k)*al;}
else if(kind<5.5){float r=length((u-.5)*2.);float g=exp(-r*r*5.)+.5*exp(-abs(r-cut)*16.)*(1.-cut);gl_FragColor=vec4(fc*g,g*.25)*al;}
else{c=texture2D(s,tx);c.rgb=mix(mix(night(c.rgb,c.a),c.rgb,.6)*1.06,c.rgb*vec3(1.02,1.06,1.2)+c.a*vec3(.16,.20,.34),cut);gl_FragColor=c*al;}}`

// a figure bends smoothly on a fine grid; what is small needs a coarse one, a disc none
const GRIDS = { fine: [40, 60], coarse: [10, 12], flat: [1, 1] }

export function createPainter(canvas, rig, { small = false } = {}) {
  const gl = canvas.getContext('webgl', { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: 'high-performance' })
  if (!gl) return null
  const meshes = {}
  let program, at = {}, textures = {}, pending = {}, dead = false

  const compile = (type, source) => {
    const x = gl.createShader(type)
    gl.shaderSource(x, source)
    gl.compileShader(x)
    return x
  }
  const start = () => {
    program = gl.createProgram()
    gl.attachShader(program, compile(gl.VERTEX_SHADER, vertex(rig)))
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAGMENT))
    gl.bindAttribLocation(program, 0, 'a')
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return false
    gl.useProgram(program)
    at = {}
    textures = {}
    pending = {}
    const mesh = []
    for (const [grid, [cols, rows]] of Object.entries(GRIDS)) {
      meshes[grid] = [mesh.length / 2, cols * rows * 6]
      for (let y = 0; y < rows; y++) for (let x = 0; x < cols; x++) {
        const [a, b, c, d] = [x / cols, y / rows, (x + 1) / cols, (y + 1) / rows]
        mesh.push(a, b, c, b, a, d, c, b, c, d, a, d)
      }
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(mesh), gl.STATIC_DRAW)
    gl.enableVertexAttribArray(0)
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
    gl.enable(gl.BLEND)
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
    // the shapes drawn without a picture still need a texture bound
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture())
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4))
    return true
  }
  const place = (name) => (at[name] === undefined ? (at[name] = gl.getUniformLocation(program, name)) : at[name])
  const set = (name, ...v) => gl[`uniform${v.length}f`](place(name), ...v)

  // unpacked away from the main thread, so that a new pose does not stop the animation
  const picture = async (url) => {
    try {
      const blob = await (await fetch(url)).blob()
      const bitmap = await createImageBitmap(blob, { premultiplyAlpha: 'premultiply' })
      if (!small) return bitmap
      const half = await createImageBitmap(bitmap, { premultiplyAlpha: 'premultiply', resizeWidth: Math.ceil(bitmap.width / 2), resizeHeight: Math.ceil(bitmap.height / 2), resizeQuality: 'medium' })
      bitmap.close()
      return half
    } catch {
      const image = new Image()
      image.src = url
      await image.decode()
      return image
    }
  }
  // a pose is asked for once; the phone keeps it at half the size
  const load = (name, url) => (pending[name] ||= picture(url).then((source) => {
    if (dead || gl.isContextLost()) return
    const texture = gl.createTexture()
    gl.bindTexture(gl.TEXTURE_2D, texture)
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source)
    source.close?.()
    for (const [k, v] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE], [gl.TEXTURE_MIN_FILTER, gl.LINEAR]]) {
      gl.texParameteri(gl.TEXTURE_2D, k, v)
    }
    textures[name] = texture
  }).catch((e) => { delete pending[name]; throw e }))

  const quad = (box, kind, alpha = 1, cut = 2, grid = 'flat') => {
    set('b', ...box)
    set('kind', kind)
    set('al', alpha)
    set('cut', cut)
    gl.drawArrays(gl.TRIANGLES, ...meshes[grid])
  }
  const sprite = (name, box, kind, alpha, cut) => {
    const part = rig.parts[name]
    const texture = textures[part ? 'parts' : name]
    if (!texture) return
    gl.bindTexture(gl.TEXTURE_2D, texture)
    if (part) {
      const [[, , w, h], [x, y]] = part
      const [W, H] = rig.sheet
      set('uv', x / W, y / H, w / W, h / H)
    } else set('uv', 0, 0, 1, 1)
    quad(box, kind, alpha, cut, part ? 'coarse' : 'fine')
  }
  if (!start()) return null

  return {
    gl, set, quad, sprite, load, restart: start,
    has: (name) => !!textures[name],
    clear(width, height) {
      if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height }
      gl.viewport(0, 0, width, height)
      gl.clearColor(0, 0, 0, 0)
      gl.clear(gl.COLOR_BUFFER_BIT)
    },
    destroy() { dead = true; Object.values(textures).forEach((x) => gl.deleteTexture(x)); textures = {} },
  }
}
