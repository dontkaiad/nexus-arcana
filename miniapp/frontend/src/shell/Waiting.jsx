// «Ждёт тебя»: one question at a time, one press to answer. Nothing to decide, no block.
export function Waiting({ cards, answered, onAnswer, onOpen }) {
  const card = cards[0]
  if (!card) return null
  return (
    <section className="glass card waiting" aria-label="Ждёт тебя">
      <div className="top"><h2>Ждёт тебя</h2><small>{answered + 1} из {answered + cards.length}</small></div>
      <button type="button" className="ask" onClick={() => onOpen(card)}>{card.question}</button>
      <small>{card.section}</small>
      <div className="btns">
        <button type="button" className="btn go" onClick={() => onAnswer(card, card.yes)}>{card.yes.label}</button>
        <button type="button" className="btn" onClick={() => onAnswer(card, card.no)}>{card.no.label}</button>
      </div>
    </section>
  )
}

// inside a section the computer keeps one line of the day
export function Strip({ next, waiting, onHome }) {
  return (
    <button type="button" className="glass strip" onClick={onHome}>
      {next
        ? <><span>Дальше</span>{next.time && <time>{next.time}</time>}<b>{next.title}</b></>
        : <b>На сегодня всё</b>}
      {waiting > 0 && <small>Ждёт тебя: {waiting}</small>}
    </button>
  )
}
