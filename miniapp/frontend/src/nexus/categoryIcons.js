// The one table «category → icon» (Phosphor, duotone, one colour). Keys are the names without the data's emoji; the stored
// values stay as they are. An unknown category gets the neutral icon.
import {
  ArrowsClockwise, Books, BowlFood, Flame, Cards, Cat, CoatHanger, CreditCard, DeviceMobile, Drop, FirstAid, House, Plant,
  Repeat, Sparkle, Tag,
} from '@phosphor-icons/react'

const ICONS = {
  'Коты': Cat, 'Продукты': BowlFood, 'Жильё': House, 'Жилье': House, 'Дом': House, 'Здоровье': FirstAid, 'Бьюти': Sparkle,
  'Гардероб': CoatHanger, 'Подписки': ArrowsClockwise, 'Техника': DeviceMobile, 'Хобби/Учеба': Books, 'Привычки': Repeat,
  'Прочее': CreditCard, 'Расходники': Flame, 'Травы/Масла': Plant, 'Карты/Колоды': Cards, 'Бартер': Drop,
}

export const categoryIcon = (name) => ICONS[name] || Tag
