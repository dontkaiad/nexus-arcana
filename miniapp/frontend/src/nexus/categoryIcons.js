// The one table «category → icon» (Phosphor, duotone, one colour). Keys are the names without the data's emoji; the stored
// values stay as they are. An unknown category gets the neutral icon.
import {
  ArrowsClockwise, Bank, Books, BowlFood, Briefcase, Cards, Cat, CoatHanger, Code, CreditCard, DeviceMobile, FileText, Flame, FirstAid, ForkKnife,
  House, Megaphone, Plant, Repeat, Sparkle, Swap, Tag, Truck, UsersThree,
} from '@phosphor-icons/react'

const ICONS = {
  'Коты': Cat, 'Продукты': BowlFood, 'Кафе/Доставка': ForkKnife, 'Жильё': House, 'Жилье': House, 'Дом': House, 'Здоровье': FirstAid,
  'Бьюти': Sparkle, 'Гардероб': CoatHanger, 'Ателье': CoatHanger, 'Подписки': ArrowsClockwise, 'Техника': DeviceMobile,
  'Хобби/Учеба': Books, 'Хобби и учёба': Books, 'Привычки': Repeat, 'Боты': Code, 'Разработка': Code, 'Работа': Briefcase,
  'Личный бренд': Megaphone, 'Люди': UsersThree, 'Транспорт': Truck, 'Дорога и доставки': Truck, 'Документы и деньги': Bank,
  'Документы': FileText, 'Дела с деньгами': Bank, 'Встречи и люди': UsersThree,
  'Расходники': Flame, 'Травы/Масла': Plant, 'Карты/Колоды': Cards, 'Бартер': Swap, 'Прочее': CreditCard,
}

export const categoryIcon = (name) => ICONS[name] || Tag
