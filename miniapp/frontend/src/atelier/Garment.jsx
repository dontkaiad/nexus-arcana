// A thing without a photo is drawn: the outline by what it is, in its own colour. A photo always wins.
const S = {
  tee: 'M20 12 L8 19 L13 30 L18 27 V54 H46 V27 L51 30 L56 19 L44 12 C41 18 23 18 20 12Z',
  knit: 'M21 12 L9 21 L6 50 H14 L18 31 V54 H46 V31 L50 50 H58 L55 21 L43 12 C40 17 24 17 21 12Z',
  coat: 'M22 8 L10 16 L7 46 H15 L17 30 L14 58 H50 L47 30 L49 46 H57 L54 16 L42 8 L32 22Z',
  pants: 'M19 8 H45 L49 57 H36 L32 24 L28 57 H15Z',
  skirt: 'M22 14 H42 L53 52 C42 57 22 57 11 52Z',
  dress: 'M23 7 L27 15 L24 28 L12 55 C24 60 40 60 52 55 L40 28 L37 15 L41 7 L36 11 H28Z',
  boots: 'M16 8 H34 V36 C40 40 50 40 52 48 V55 H16Z',
  shoes: 'M8 30 L20 28 L34 38 L54 42 C58 44 58 50 56 52 H8Z',
  bag: 'M12 26 H52 L55 55 H9Z',
  ring: 'M32 22 A17 17 0 1 0 32.1 22 M32 28 A11 11 0 1 1 31.9 28Z',
  scarf: 'M16 14 C26 24 38 24 48 14 L52 22 C48 28 44 30 40 31 L44 56 H32 L30 32 C22 30 16 27 12 22Z',
  bottle: 'M26 6 H38 V15 L44 22 V57 H20 V22 L26 15Z',
  perfume: 'M27 8 H37 V18 H27Z M16 22 H48 V56 H16Z',
}
const WORDS = [[/пальто|куртк|плащ|пиджак|жакет|бомбер|шуб|тренч/i, 'coat'], [/платье/i, 'dress'], [/юбк/i, 'skirt'], [/брюк|джинс|карго|шорт|легинс|штан/i, 'pants'], 
  [/свитер|худи|водолазк|кардиган|лонгслив|рубаш|джемпер/i, 'knit'], [/ботин|сапог|берц|казак/i, 'boots'], [/кроссов|туфл|кед|лофер|тапк/i, 'shoes'],
  [/сумк|рюкзак|шопер/i, 'bag'], [/шарф|платок/i, 'scarf']]
const TYPE = { clothing: 'tee', shoes: 'shoes', jewelry: 'ring', accessory: 'bag', perfume: 'perfume', care: 'bottle', hygiene: 'bottle' }
export const kindOf = (item) => WORDS.find(([re]) => re.test(item.name))?.[1] || TYPE[item.type] || 'tee'

export default function Garment({ item }) {
  if (item.photo) return <img className="at-pic" src={item.photo} alt="" loading="lazy" decoding="async" />
  const kind = kindOf(item)
  return (
    <svg className="at-pic drawn" viewBox="0 0 64 64" aria-hidden="true" style={{ '--c': item.hex || '#b9a7a0' }}>
      <path d={S[kind]} fillRule="evenodd" />
      {kind === 'bag' && <path className="line" d="M22 26 C22 10 42 10 42 26" />}
      {kind === 'coat' && <path className="line" d="M32 22 V58" />}
      {kind === 'pants' && <path className="line" d="M18.6 14 H45.4" />}
    </svg>
  )
}
