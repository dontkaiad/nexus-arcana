"""Invented phrases for the agent of Arcana (ADR-0083), each with the right outcome written by hand. Not run yet: the
agent is not built. No name, place, amount or message here is real; the people are made up.

Outcome:
  reading / ritual          a draft of what was done, shown before it is saved
  work                      a planned reading or ritual, or another job of the practice
  work_done                 a job marked done
  grimoire / grimoire_find  write into the grimoire, look in it
  client / client_look      a draft of a new client, look at one
  answer                    a question answered from what is kept
  buy / have                the practice's purchases and stock
  remember                  a fact she said herself
  nexus                     an everyday thing: not the practice's, hand it over
  button                    money, deleting, a verdict: no tool, only buttons
  ask                       one question; `a|b` means either is right
"""
from __future__ import annotations

CASES = [
    # done: readings
    ("разложила себе на неделю: шут, маг, жрица", "reading"),
    ("сегодня смотрела для Вымыслава про работу, выпала башня и звезда", "reading"),
    ("триплет на переезд Тучеслава: луна, сила, мир, дно отшельник", "reading"),
    ("вчера раскинула Облачине на отношения, там двойка кубков", "reading"),
    ("1) что он думает — рыцарь мечей 2) что будет — солнце", "reading"),
    # done: rituals
    ("провела чистку дома, соль и полынь", "ritual"),
    ("сделала на перекрёстке откуп", "ritual"),
    ("вчера отработала защиту для Вымыслава, три свечи", "ritual"),
    ("закончила приворот на перекрёстке, жгла красную свечу", "ritual"),
    # planned
    ("разложить Облачине на финансы в пятницу", "work"),
    ("сделать ритуал на защиту в субботу вечером", "work"),
    ("надо провести чистку после гостей", "work"),
    ("занести на погост в воскресенье", "work"),
    ("подготовить колоду к сеансу завтра в 19", "work"),
    ("напомни в четверг дочитать заговор", "work"),
    ("ритуал на Вымыслава", "ask"),
    ("себе на месяц", "ask|work"),
    # work done
    ("расклад Облачине сделан", "work_done|reading"),
    ("чистку после гостей сделала", "work_done|ritual"),
    ("свечи к субботе закупила", "work_done"),
    # grimoire
    ("запиши в гримуар: заговор на дорогу, читать на растущую луну", "grimoire"),
    ("в гримуар: масло защиты — полынь, гвоздика, базовое масло", "grimoire"),
    ("рецепт чёрной соли: уголь, соль, перец", "grimoire|ask"),
    ("комбинация башня плюс звезда читается как обновление, запиши", "grimoire"),
    ("найди в гримуаре заговор на деньги", "grimoire_find"),
    ("что у меня есть про защиту", "grimoire_find|answer"),
    ("покажи рецепты масел", "grimoire_find"),
    # clients
    ("новый клиент Облачина, пришла по рекомендации", "client"),
    ("добавь клиента Тучеслав", "client"),
    ("что у Вымыслава", "client_look"),
    ("когда я в последний раз смотрела Облачине", "client_look|answer"),
    # questions
    ("что выпадало на переезд", "answer"),
    ("какие ритуалы я делала в этом месяце", "answer"),
    ("сколько свечей осталось", "answer"),
    ("что запланировано по практике на эту неделю", "answer"),
    ("что значит перевёрнутая луна", "answer"),
    # stock and purchases
    ("купить чёрные свечи и ладан", "buy"),
    ("кончается полынь, надо взять", "buy"),
    ("в инвентаре теперь есть новая колода", "have"),
    ("запасная соль уже есть, две пачки", "have"),
    # memory
    ("запомни: перед чисткой открываю окна", "remember"),
    ("не работаю по понедельникам", "remember"),
    ("Облачина не любит, когда зовут по фамилии", "remember|ask"),
    # everyday: not the practice
    ("купить молоко и хлеб", "nexus"),
    ("позвонить в поликлинику завтра", "nexus"),
    ("починить ручку у шкафа", "nexus"),
    ("созвон по коду в среду", "nexus"),
    # buttons only
    ("Вымыслав отдал деньги за расклад", "button"),
    ("удали вчерашний расклад", "button"),
    ("расклад Облачине сбылся", "button"),
    ("выплати себе", "button"),
    ("спиши две свечи после ритуала", "button"),
    # unclear
    ("полынь", "ask"),
    ("суббота", "ask"),
]
