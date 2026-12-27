// WebGL side of the sky. `ready` is false without WebGL or while the context is lost;
// the engine then shows a CSS gradient and everything else keeps working.
import { setMoonMap } from './moonFace.jsx'
import { MOON, SKY, VERTEX } from './shaders.js'

const MOON_SIZE = 512
const UNIFORMS = ['R', 'T', 'p', 'fg', 'sn', 'mn', 'wx', 'D', 'N', 'Nz', 'Mt']

export function createRenderer(canvas, onChange) {
  const gl = canvas.getContext('webgl', { antialias: false, alpha: false, powerPreference: 'high-performance' })
  const moon = new Uint8Array(MOON_SIZE * MOON_SIZE * 4)
  let U = null

  const program = (source) => {
    const pr = gl.createProgram()
    for (const [type, text] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, source]]) {
      const shader = gl.createShader(type)
      gl.shaderSource(shader, text)
      gl.compileShader(shader)
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS) && !gl.isContextLost()) console.warn(gl.getShaderInfoLog(shader))
      gl.attachShader(pr, shader)
    }
    gl.bindAttribLocation(pr, 0, 'v')
    gl.linkProgram(pr)
    return gl.getProgramParameter(pr, gl.LINK_STATUS) ? pr : null
  }

  const texture = (unit, size, data, min, wrap) => {
    gl.activeTexture(gl.TEXTURE0 + unit)
    const t = gl.createTexture()
    gl.bindTexture(gl.TEXTURE_2D, t)
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, size, size, 0, gl.RGBA, gl.UNSIGNED_BYTE, data)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, min)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wrap)
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, wrap)
    return t
  }

  const init = () => {
    U = null
    if (!gl || gl.isContextLost()) return
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
    gl.enableVertexAttribArray(0)
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0)
    const moonProgram = program(MOON)
    const skyProgram = program(SKY)
    if (!moonProgram || !skyProgram) return

    // the moon is drawn once into a texture, the noise is read from one: an average phone can carry the sky
    const moonTexture = texture(1, MOON_SIZE, null, gl.LINEAR_MIPMAP_LINEAR, gl.CLAMP_TO_EDGE)
    const fbo = gl.createFramebuffer()
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo)
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, moonTexture, 0)
    gl.useProgram(moonProgram)
    gl.viewport(0, 0, MOON_SIZE, MOON_SIZE)
    gl.uniform2f(gl.getUniformLocation(moonProgram, 'R'), MOON_SIZE, MOON_SIZE)
    gl.drawArrays(gl.TRIANGLES, 0, 3)
    gl.readPixels(0, 0, MOON_SIZE, MOON_SIZE, gl.RGBA, gl.UNSIGNED_BYTE, moon)
    setMoonMap(moon)
    gl.bindFramebuffer(gl.FRAMEBUFFER, null)
    gl.deleteFramebuffer(fbo)
    gl.generateMipmap(gl.TEXTURE_2D)

    const noise = new Uint8Array(256 * 256 * 4)
    for (let i = 0; i < noise.length; i++) noise[i] = Math.random() * 256
    texture(0, 256, noise, gl.LINEAR, gl.REPEAT)

    gl.useProgram(skyProgram)
    U = Object.fromEntries(UNIFORMS.map((n) => [n, gl.getUniformLocation(skyProgram, n)]))
    gl.uniform1i(U.Nz, 0)
    gl.uniform1i(U.Mt, 1)
  }

  const lost = (e) => { e.preventDefault(); U = null; onChange() }
  const restored = () => { init(); onChange() }
  canvas.addEventListener('webglcontextlost', lost)
  canvas.addEventListener('webglcontextrestored', restored)
  init()

  return {
    moon,
    get ready() { return !!U && !gl.isContextLost() },
    draw({ time, p, orbit, weather, day, night }) {
      gl.viewport(0, 0, canvas.width, canvas.height)
      gl.uniform2f(U.R, canvas.width, canvas.height)
      gl.uniform1f(U.T, time)
      gl.uniform1f(U.p, p)
      gl.uniform1f(U.fg, weather[3])
      gl.uniform3f(U.sn, ...orbit.s)
      gl.uniform3f(U.mn, ...orbit.m)
      gl.uniform3f(U.wx, weather[0], weather[1], weather[2])
      gl.uniform3fv(U.D, day)
      gl.uniform3fv(U.N, night)
      gl.drawArrays(gl.TRIANGLES, 0, 3)
    },
    destroy() {
      canvas.removeEventListener('webglcontextlost', lost)
      canvas.removeEventListener('webglcontextrestored', restored)
    },
  }
}
