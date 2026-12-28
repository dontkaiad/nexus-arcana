// The sections of both modes. A new module is one entry here: it gets a tile on the phone, a line in the computer's list and its screen.
// `hint` is the tile's second line; the number comes from /api/sections and is shown only when there is a real one.
import { CalendarLink, ClosedTasks } from '../nexus/Tasks.jsx'
import { NxFinance } from '../nexus/Finance.jsx'
import { NxLists } from '../nexus/Lists.jsx'
import { NxMemory } from '../nexus/Memory.jsx'
import PeopleTab from '../people/PeopleTab.jsx'
import CatsTab from '../cats/CatsTab.jsx'
import { ArSessions } from '../arcana/Sessions.jsx'
import { ArClients } from '../arcana/Clients.jsx'
import { ArInventory, ArRituals } from '../arcana/Rituals.jsx'
import { ArGrimoire } from '../arcana/Grimoire.jsx'
import { ArChecklists, ClosedWorks } from '../arcana/Work.jsx'
import { MoonPhasesSheet } from '../sheets/Profile.jsx'
import { Sheet } from '../ui/primitives.jsx'
import { plural } from '../helpers.js'
import { Cash, Notes } from './extra.jsx'
import { Week } from './Week.jsx'
import Atelier from '../atelier/Atelier.jsx'
import Booking from '../booking/Booking.jsx'

const counted = (one, few, many, empty) => (n) => (n ? `${n} ${plural(n, one, few, many)}` : empty)
const text = (s) => () => s

export const SECTIONS = {
  nexus: [
    { key: 'mem', label: 'Память', icon: 'brain', hint: counted('факт', 'факта', 'фактов', 'что ты рассказала'),
      render: (c) => <NxMemory s={c.s} openAdhd={c.openAdhd} openClientFromPeople={c.openClientFromPeople} /> },
    { key: 'ppl', label: 'Люди', icon: 'ppl', hint: counted('карточка', 'карточки', 'карточек', 'твои люди'),
      render: (c) => <PeopleTab s={c.s} Sheet={Sheet} inline titleSlot={c.titleSlot} onClose={c.close} onOpenClient={c.openClientFromPeople} initialId={c.personId} /> },
    { key: 'inv', label: 'Инвентарь', icon: 'box', hint: counted('вещь', 'вещи', 'вещей', 'где что лежит'), render: (c) => <NxLists s={c.s} initialTab="inv" /> },
    { key: 'shop', label: 'Покупки', icon: 'cart', hint: counted('позиция', 'позиции', 'позиций', 'список пуст'),
      render: (c) => <NxLists s={c.s} initialTab="buy" /> },
    { key: 'money', label: 'Деньги', icon: 'coin', hint: text('траты и долги'), render: (c) => <NxFinance s={c.s} /> },
    { key: 'notes', label: 'Заметки', icon: 'note', hint: counted('заметка', 'заметки', 'заметок', 'и идеи'), render: () => <Notes /> },
    { key: 'tasks', label: 'Все дела', icon: 'chk', hint: counted('открытое', 'открытых', 'открытых', 'с подзадачами'),
      render: (c) => <Week wide={c.wide} titleSlot={c.titleSlot} onToggle={c.toggle} onOpen={c.openItem} aside={[
        { name: 'Чеклисты', render: () => <NxLists s={c.s} initialTab="check" /> },
        { name: 'Закрытые', render: () => <ClosedTasks s={c.s} openTask={c.openTask} /> },
        { name: 'Календарь на айфоне', render: () => <CalendarLink s={c.s} /> }]} /> },
    { key: 'cats', app: true, label: 'Коты', icon: 'cat', hint: counted('дело сегодня', 'дела сегодня', 'дел сегодня', 'уход и здоровье'),
      render: (c) => <CatsTab s={c.s} Sheet={Sheet} inline onClose={c.close} /> },
    { key: 'at', app: true, label: 'Ателье', icon: 'hang', hint: text('что надеть и уход'), render: (c) => <Atelier wide={c.wide} titleSlot={c.titleSlot} /> },
    { key: 'za', app: true, label: 'Заря', icon: 'star', hint: (n) => (n ? `${n} впереди` : 'встречи'),
      render: (c) => <Booking side="friends" openPractice={c.openPracticeKeys} /> },
  ],
  arcana: [
    { key: 'cli', label: 'Клиенты', icon: 'ppl', hint: counted('активный', 'активных', 'активных', 'карточки'),
      render: (c) => <ArClients s={c.s} openClient={c.openClient} /> },
    { key: 'spr', label: 'Расклады', icon: 'cards', hint: counted('ждёт проверки', 'ждут проверки', 'ждут проверки', 'все проверены'),
      render: (c) => <ArSessions s={c.s} openSession={c.openSession} sessChangedSig={c.sessChangedSig} /> },
    { key: 'rit', label: 'Ритуалы', icon: 'fire', hint: counted('впереди', 'впереди', 'впереди', 'история'),
      render: (c) => <ArRituals s={c.s} openRitual={c.openRitual} /> },
    { key: 'gri', label: 'Гримуар', icon: 'book', hint: counted('запись', 'записи', 'записей', 'записи'),
      render: (c) => <ArGrimoire s={c.s} openGrimoire={c.openGrimoire} /> },
    { key: 'ainv', label: 'Кладовая', icon: 'box', hint: counted('позиция', 'позиции', 'позиций', 'свечи, травы'), render: (c) => <ArInventory s={c.s} /> },
    { key: 'cash', label: 'Касса', icon: 'coin', hint: text('доход и статистика'), render: (c) => <Cash s={c.s} /> },
    { key: 'acal', label: 'Луна', icon: 'cal', hint: text('календарь фаз'), render: (c) => <MoonPhasesSheet s={c.s} open /> },
    { key: 'anote', label: 'Работы', icon: 'chk', hint: counted('в процессе', 'в процессе', 'в процессе', 'задачи практики'),
      render: (c) => <Week night wide={c.wide} titleSlot={c.titleSlot} onToggle={c.toggle} onOpen={c.openItem} aside={[
        { name: 'Чеклисты', render: () => <ArChecklists s={c.s} /> },
        { name: 'Завершённые', render: () => <ClosedWorks s={c.s} openWork={c.openWork} /> }]} /> },
    { key: 'za', app: true, label: 'Заря', icon: 'star', hint: (n) => (n ? `${n} впереди` : 'консультации'), render: () => <Booking side="arcana" /> },
  ],
}

export const LABELS = Object.fromEntries(
  Object.values(SECTIONS).flat().map((x) => [x.key, x.label]).concat([['tasks', 'Дела']]),
)
