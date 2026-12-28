// A thing without a photo is drawn: the outline by what it is, in its own colour. A photo always wins.
import { isDark, kindOf, S } from './garments.js'

const NO_COLOUR = '#b9a7a0'

export default function Garment({ item }) {
  if (item.photo) return <img className="at-pic" src={item.photo} alt="" loading="lazy" decoding="async" />
  const [outline, details, cord] = S[kindOf(item)]
  const hex = item.hex || NO_COLOUR
  return (
    <svg className={`at-pic drawn${isDark(hex) ? ' dark' : ''}`} viewBox="0 0 64 64" aria-hidden="true" style={{ '--c': hex }}>
      {cord && <path className="cord" d={cord} />}
      <path d={outline} fillRule="evenodd" />
      {details && <path className="line" d={details} />}
    </svg>
  )
}
