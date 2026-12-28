// How a thing without a photo is drawn: which outline fits its name. Pure, tested without a browser.
// `S[kind]` = [the outline, the details over it, the thin parts beside it (a strap, a cord)]: most of a wardrobe is black,
// the details tell one black thing from another.
export const S = {
  tee: ['M20 12 L8 19 L13 30 L18 27 V54 H46 V27 L51 30 L56 19 L44 12 C41 18 23 18 20 12Z'],
  tank: ['M21 8 V16 C21 24 18 27 14 29 V56 H50 V29 C46 27 43 24 43 16 V8 H37 C37 20 27 20 27 8Z'],
  body: ['M21 7 V15 C21 22 19 25 16 27 L18 41 L28 58 H36 L46 41 L48 27 C45 25 43 22 43 15 V7 H37 C37 19 27 19 27 7Z', 'M18 41 C24 43 28 49 28 58 M46 41 C40 43 36 49 36 58'],
  bra: ['M14 10 H18 L21 25 C26 24 30 27 32 32 C34 27 38 24 43 25 L46 10 H50 L54 38 C53 48 37 49 32 41 C27 49 11 48 10 38Z', 'M21 25 C16 28 12 32 10 38 M43 25 C48 28 52 32 54 38 M32 32 V41'],
  briefs: ['M9 16 H55 L53 29 C44 31 38 39 37 50 H27 C26 39 20 31 11 29Z', 'M9.6 21 H54.4'],
  corset: ['M17 12 C22 8 28 10 32 16 C36 10 42 8 47 12 C44 24 43 28 46 37 C48 44 48 50 47 54 L32 59 L17 54 C16 50 16 44 18 37 C21 28 20 24 17 12Z', 'M28 20 L36 26 M36 20 L28 26 M28 30 L36 36 M36 30 L28 36 M28 40 L36 46 M36 40 L28 46 M23 14 C25 28 22 40 22 55 M41 14 C39 28 42 40 42 55'],
  shirt: ['M23 8 L10 16 L6 45 H14 L17 30 V56 H47 V30 L50 45 H58 L54 16 L41 8 L32 16Z', 'M23 8 L25 20 L32 16 L39 20 L41 8 M32 16 V56 M37 28 H43 V35 H37Z'],
  hoodie: ['M21 15 C21 3 43 3 43 15 L54 22 L58 51 H50 L47 33 V56 H17 V33 L14 51 H6 L10 22Z', 'M26 16 C26 8 38 8 38 16 C36 22 28 22 26 16Z M30 21 V29 M34 21 V29 M24 41 H40 L44 51 H20Z'],
  knit: ['M21 12 L9 21 L6 50 H14 L18 31 V54 H46 V31 L50 50 H58 L55 21 L43 12 C40 17 24 17 21 12Z', 'M18 48 H46 M7 45 H15 M49 45 H57'],
  neck: ['M25 5 H39 V13 L54 21 L58 50 H50 L46 31 V56 H18 V31 L14 50 H6 L10 21 L25 13Z', 'M25 10 H39 M18 50 H46'],
  jacket: ['M22 9 L10 17 L6 47 H14 L17 31 V53 H47 V31 L50 47 H58 L54 17 L42 9 C38 14 26 14 22 9Z', 'M32 13 V53 M17 47 H47 M22 32 L27 40 M42 32 L37 40'],
  biker: ['M21 8 L10 16 L6 46 H14 L17 31 V52 H47 V31 L50 46 H58 L54 16 L43 8 L32 21Z', 'M21 8 L20 20 L28 26 L32 21 M43 8 L44 20 L36 26 L32 21 M37 26 L26 52 M17 46 H47 M39 36 L44 33'],
  coat: ['M22 8 L10 16 L7 46 H15 L17 30 L14 58 H50 L47 30 L49 46 H57 L54 16 L42 8 L32 22Z', 'M32 22 V58 M22 8 L25 21 L32 22 L39 21 L42 8 M20 40 H27 M37 40 H44'],
  pants: ['M19 8 H45 L49 57 H36 L32 24 L28 57 H15Z', 'M18.6 14 H45.4 M17 32 H26 V41 H16.4 M47 32 H38 V41 H47.6'],
  leggings: ['M21 7 H43 L45 28 L41 57 H34 L32 23 L30 57 H23 L19 28Z', 'M20.6 13 H43.4'],
  shorts: ['M15 13 H49 L54 45 H35 L32 30 L29 45 H10Z', 'M14 19 H50 M32 19 V30'],
  tights: ['M21 5 H43 L44 26 L41 48 L47 55 V58 H36 L32 22 L28 58 H17 V55 L23 48 L20 26Z', 'M20.8 10 H43.2 M23 48 L28 53 M41 48 L36 53'],
  stockings: ['M11 7 H27 L25 44 L30 53 V58 H17 L14 44Z M37 7 H53 L50 44 L47 58 H34 V53 L39 44Z', 'M11.6 15 H26.4 M37.6 15 H52.4'],
  socks: ['M22 7 H41 V33 L53 43 C58 49 53 58 46 56 L26 46 C22 44 22 41 22 37Z', 'M22 14 H41 M22 38 C28 38 32 42 30 48'],
  skirt: ['M22 14 H42 L53 52 C42 57 22 57 11 52Z', 'M20.6 19 H43.4 M28 26 L24 54 M36 26 L40 54'],
  dress: ['M23 7 L27 15 L24 28 L12 55 C24 60 40 60 52 55 L40 28 L37 15 L41 7 L36 11 H28Z', 'M24 28 H40'],
  boots: ['M16 6 H35 V34 C41 39 53 39 54 48 V57 H15 V48Z', 'M15 50 H54 M27 14 H35 M27 20 H35 M27 26 H35 M28 32 H35'],
  tall: ['M21 3 H39 L38 43 C46 46 53 46 53 52 V58 H20 L23 40Z', 'M21.4 9 H38.7 M20.6 53 H53'],
  shoes: ['M8 28 L20 26 L35 36 L54 41 C59 43 59 50 57 53 H8Z', 'M8 47 H58 M23 28 L19 33 M28 31 L24 36 M33 34 L29 39'],
  sandals: ['M6 44 C20 40 42 42 58 45 V55 H6Z', '', 'M12 43 C14 25 28 26 32 42 M34 42 C40 29 50 32 53 44'],
  gloves: ['M20 57 V41 L9 29 C7 25 12 21 16 24 L22 30 V13 H29 V10 H36 V13 H42 V17 H48 V40 C48 46 45 49 45 57Z', 'M29 13 V28 M36 13 V28 M42 17 V29 M20 50 H46'],
  hat: ['M10 42 C10 20 22 9 32 9 C42 9 54 20 54 42 V54 H10Z', 'M10 42 H54 M21 42 V54 M32 42 V54 M43 42 V54'],
  belt: ['M4 25 H52 L60 32 L52 39 H4Z', 'M7 20 H21 V44 H7Z M14 32 H25 M35 32 H35.1 M42 32 H42.1 M49 32 H49.1'],
  tie: ['M26 6 H38 L36 16 L43 48 L32 59 L21 48 L28 16Z', 'M28 16 H36'],
  glasses: ['M5 22 H59 V28 C58 42 53 45 46 45 C38 45 35 40 34 31 H30 C29 40 26 45 18 45 C11 45 6 42 5 28Z', 'M12 28 L18 38 M40 28 L46 38'],
  watch: ['M24 5 H40 L42 17 C46 19 47 22 47 26 V38 C47 42 46 45 42 47 L40 59 H24 L22 47 C18 45 17 42 17 38 V26 C17 22 18 19 22 17Z', 'M23 23 H41 V41 H23Z M32 27 V33 L36 36'],
  bag: ['M12 26 H52 L55 55 H9Z', '', 'M22 26 C22 10 42 10 42 26'],
  backpack: ['M15 24 C15 8 49 8 49 24 V54 C49 57 47 58 45 58 H19 C17 58 15 57 15 54Z', 'M21 34 H43 V51 H21Z M21 40 H43', 'M26 12 C26 3 38 3 38 12'],
  scarf: ['M16 14 C26 24 38 24 48 14 L52 22 C48 28 44 30 40 31 L44 56 H32 L30 32 C22 30 16 27 12 22Z', 'M33 50 H43 M30 32 L40 31'],
  ring: ['M32 22 A17 17 0 1 0 32.1 22 M32 28 A11 11 0 1 1 31.9 28Z'],
  pendant: ['M32 33 C39 42 42 46 42 50 A10 10 0 1 1 22 50 C22 46 25 42 32 33Z', '', 'M10 5 C11 22 25 26 32 33 C39 26 53 22 54 5'],
  chain: ['M4 32 A28 19 0 1 0 60 32 A28 19 0 1 0 4 32Z M11 32 A21 12 0 1 1 53 32 A21 12 0 1 1 11 32Z', 'M32 13 V20 M32 44 V51 M17 16 L21 22 M47 16 L43 22 M17 48 L21 42 M47 48 L43 42 M4 32 H11 M53 32 H60'],
  earring: ['M27 24 H37 L35 52 L32 60 L29 52Z', '', 'M32 24 V15 C32 3 46 5 44 15'],
  hanger: ['M4 47 L32 28 L60 47 V52 H4Z M16 47 H48 L32 36Z', '', 'M32 28 V22 C41 20 39 9 32 9 C28 9 25 12 25 16'],
  bottle: ['M26 6 H38 V15 L44 22 V57 H20 V22 L26 15Z', 'M20 32 H44 M20 46 H44'],
  tube: ['M16 6 H48 L43 46 H21Z M24 48 H40 V58 H24Z', 'M16.6 12 H47.4'],
  brush: ['M25 6 H39 V24 H25Z M28 26 H36 L38 59 H26Z', 'M25 12 H39 M25 18 H39'],
  razor: ['M10 8 H54 V22 H10Z M28 24 H36 L38 59 H26Z', 'M14 13 H50 M14 17 H50'],
  pack: ['M12 14 H52 L54 56 H10Z', 'M11.4 26 H52.6 M27 26 V34 H37 V26'],
  perfume: ['M27 8 H37 V18 H27Z M16 22 H48 V56 H16Z', 'M22 32 H42 V46 H22Z'],
}

// The name of a thing begins with what it is («пальто с ремнём»), so the word that stands first decides, not the order here.
// Nouns only: «джинсовая рубашка» is a shirt.
const at = (words) => new RegExp(`(?:^|[^а-я])(?:${words})`)      // no lookbehind: an old WebView would not open the app at all
const SHOES = [[at('ботин|ботильон|полусапо|сапо|берц|казак|челси|угги|валенк'), 'boots'], [at('ботфорт'), 'tall'],
  [at('сандал|босонож|шлепан|шлепк|сланц|вьетнамк'), 'sandals'], [at('кросс|кеды|кед(?![а-я])|туфл|лофер|тапк|тапоч|балетк|мокасин|слипон'), 'shoes']]
const WEAR = [...SHOES,
  [at('косух'), 'biker'], [at('куртк|бомбер|ветровк|джинсовк|кожанк|софтшелл|пиджак|жакет|олимпийк|анорак|дождевик'), 'jacket'],
  [at('пальто|плащ|тренч|шуб|дубленк|парк[аиу](?![а-я])|пуховик'), 'coat'],
  [at('рубаш|блуз'), 'shirt'], [at('худи|толстовк|зипк|флиск'), 'hoodie'], [at('водолазк|бадлон'), 'neck'],
  [at('свитер|свитшот|кардиган|лонгслив|джемпер|пуловер|кофт|термокофт'), 'knit'],
  [at('футболк|поло(?![а-я])'), 'tee'], [at('майк|топ(?![а-я])|топик|борцовк'), 'tank'], [at('боди(?![а-я])|купальник'), 'body'],
  [at('лифчик|лиф(?![а-я])|бюстгал|бра(?![а-я])|бралет'), 'bra'], [at('трус|слип(?:ы|ов)|стринг|шортик'), 'briefs'], [at('корсет'), 'corset'],
  [at('платье|сарафан'), 'dress'], [at('юбк'), 'skirt'], [at('шорт|бридж|велосипедк'), 'shorts'], [at('легг?инс|лосин|скинни'), 'leggings'],
  [at('джинсы|карго|штан|брюк|чинос|джоггер'), 'pants'], [at('колгот'), 'tights'], [at('чулк|чулок|гольф'), 'stockings'], [at('носк|носок'), 'socks'],
  [at('перчат|митен|вареж'), 'gloves'], [at('шапк|кепк|берет|панам|шляп'), 'hat'], [at('ремень|ремн|пояс|портупе'), 'belt'], [at('галстук'), 'tie'],
  [at('очки|очков'), 'glasses'], [at('часы|часов|watch'), 'watch'], [at('рюкзак'), 'backpack'], [at('сумк|шопер|клатч|кошел'), 'bag'],
  [at('шарф|плат(?:ок|к)|снуд|палантин|бандан'), 'scarf'],
  [at('кольц|перстен|печатк'), 'ring'], [at('кулон|подвеск|медальон|крест'), 'pendant'], [at('чокер|цеп|колье|ожерел|браслет|бусы'), 'chain'],
  [at('серьг|сереж|каффа|лабрет|пирсинг|штанг'), 'earring']]
const CARE = [[at('паст|крем|маз[ьи]|гел[ьи]'), 'tube'], [at('щетк|насадк|ершик'), 'brush'], [at('станок|станк|бритв|кассет|триммер'), 'razor'],
  [at('проклад|ежедневк|тампон|салфет|ватн|патч|пластыр'), 'pack'],
  [at('антиперспирант|дезодорант|спре[йя]|шампун|кондиционер|бальзам|маск|лосьон|масл|тоник|сыворотк|капл|мыл|пенк'), 'bottle']]
const WORDS = { shoes: SHOES, care: CARE, hygiene: CARE, perfume: [] }
// a thing whose name says only a brand: shoes are most often boots, for clothes a bare hanger is honest where a T-shirt is a guess
const OTHER = { shoes: 'boots', jewelry: 'ring', perfume: 'perfume', care: 'bottle', hygiene: 'pack' }

const found = (item) => {
  const name = (item.name || '').toLowerCase().replaceAll('ё', 'е')
  let first = null
  for (const [re, kind] of WORDS[item.type] || WEAR) {
    const i = name.search(re)
    if (i >= 0 && (!first || i < first.i)) first = { i, kind }
  }
  return first?.kind
}
export const kindOf = (item) => found(item) || OTHER[item.type] || 'hanger'

// the details must be seen: light on a dark thing, dark on a light one
export function isDark(hex) {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
  return r * .299 + g * .587 + b * .114 < 110
}
