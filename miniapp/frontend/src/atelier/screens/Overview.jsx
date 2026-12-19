import React, { useState } from "react";
import { api } from "../api.js";
import { AVAILABILITY, PRIORITIES, TYPES, costText, itemsWord, money, sumText, targetCandidates, targetLabel } from "../logic.js";
import Select from "../Select.jsx";
import { Dot, Empty, ErrorNote, Icon, PageTitle, PaletteBar, SectionTitle } from "../ui.jsx";

function Metric({ label, value, note, accent }) {
  return (
    <div className="panel metric">
      <div className="label">{label}</div>
      <div className={accent ? "metric-value accent" : "metric-value"}>{value}</div>
      {note ? <div className="metric-note">{note}</div> : null}
    </div>
  );
}

function Panel({ title, children, className = "" }) {
  return (
    <section className={`panel ${className}`}>
      <SectionTitle>{title}</SectionTitle>
      {children}
    </section>
  );
}

/** A wardrobe target that is not met yet: what was counted towards it and what is still to be bought.
 *  The owner counts a thing by hand or takes it out; a hand link wins over the import. */
function Target({ target, items, changed, onOpen }) {
  const [error, setError] = useState("");
  const candidates = targetCandidates(target, items);
  const path = (id) => `/targets/${target.id}/items/${id}`;
  async function run(call) {
    setError("");
    try { await call(); await changed(); } catch (err) { setError(err.message); }
  }
  const takeOut = (thing) => (
    <button type="button" className="icon-btn" aria-label={`Не засчитывать «${thing.name}»`}
      onClick={() => run(() => api(path(thing.id), { method: "DELETE" }))}>
      <Icon name="close" size={18} />
    </button>
  );
  return (
    <div className="target">
      <span className="grow min0">
        <span className="line-name">{targetLabel(target)}</span>
        {target.counted.length ? <span className="line-sub">засчитано:</span> : null}
        {target.counted.map((i) => (
          <span className="analog-row" key={i.id}>
            <button type="button" className="tag tag-accent" onClick={() => onOpen(i.id)}>{i.qty > 1 ? `${i.name} ×${i.qty}` : i.name}</button>
            {takeOut(i)}
          </span>
        ))}
        {target.note ? <span className="line-sub">{target.note}</span> : null}
        {target.attrs.links_note ? <span className="line-sub">{target.attrs.links_note}</span> : null}
        {target.buy.map((i) => (
          <span className="analog-row" key={i.id}>
            <button type="button" className="more buy" onClick={() => onOpen(i.id)}>
              купить: {i.purchase_no ? `№ ${i.purchase_no} · ` : ""}{i.name}
            </button>
            {takeOut(i)}
          </span>
        ))}
        {candidates.length ? (
          <Select label={`Засчитать в «${targetLabel(target)}»`} quietLabel value="" placeholder="+ засчитать вещь…"
            options={candidates.map((i) => ({ value: String(i.id), label: i.state === "wishlist" ? `${i.name} · вишлист` : i.name }))}
            onChange={(id) => run(() => api(path(id), { method: "PUT" }))} />
        ) : null}
        <ErrorNote>{error}</ErrorNote>
      </span>
      <span className="badge nowrap">есть {target.have} из {target.target_qty}</span>
    </div>
  );
}

function Shortage({ item, onOpen }) {
  const analog = item.analogs[0];
  return (
    <button type="button" className="line-btn" onClick={() => onOpen(item.id)}>
      <span className="grow min0">
        <span className="line-name">{item.name}</span>
        <span className="line-sub">
          {analog
            ? `Аналог${analog.state === "wishlist" ? " из вишлиста" : ""}: ${analog.name}${analog.price === null ? "" : ` · ${costText(analog)}`}`
            : "Аналогов пока нет"}
        </span>
      </span>
      <span className={`badge status-${item.availability}`}>{AVAILABILITY[item.availability]}</span>
    </button>
  );
}

export default function Overview({ summary, items, changed, onOpen, onAdd }) {
  const { owned, wishlist, missing } = summary;
  const date = new Intl.DateTimeFormat("ru-RU", { weekday: "short", day: "numeric", month: "long" }).format(new Date());
  const shortage = [...missing.out, ...missing.running_low];
  const types = summary.by_type.filter((t) => t.have);
  const most = Math.max(1, ...types.map((t) => t.have));
  const targets = summary.targets || [];
  const unmet = targets.filter((t) => t.have < t.target_qty);
  const nothing = !summary.total && !summary.archived && !targets.length;

  return (
    <>
      <PageTitle over={date.replace(",", " ·")}
        action={<button type="button" className="btn btn-fill only-desktop" onClick={() => onAdd({})}><Icon name="plus" size={18} /> Добавить вещь</button>}>
        Обзор
      </PageTitle>
      {nothing ? (
        <Empty title="Гардероб пока пуст"
          action={(
            <div className="row center">
              <button type="button" className="btn btn-fill" onClick={() => onAdd({})}>Добавить первую вещь</button>
              <a className="btn btn-line" href="#/profile">Заполнить профиль</a>
            </div>
          )}>
          Появятся стоимость гардероба, что заканчивается, чего не хватает и палитра.
        </Empty>
      ) : (
        <>
          <section className="metrics" aria-label="Сводка">
            <Metric label="Вещей" value={owned.count} note={`носится ${owned.in_use} · в починке ${owned.repair}`} />
            <Metric label="Стоимость гардероба" value={sumText(owned, true)}
              note={owned.priced ? `в среднем ${money(Math.round(owned.cost / owned.priced))}` : "цены не заполнены"} />
            <Metric label="Заканчивается" accent value={shortage.length}
              note={missing.out.length ? `нет в наличии: ${missing.out.length}` : "всё на месте"} />
            <Metric label="Вишлист" value={wishlist.count} note={`${sumText(wishlist)} · в приоритете\u00a0${wishlist.top_priority}`} />
          </section>

          <div className="columns">
            <Panel title="Закончилось">
              {shortage.length ? shortage.map((item) => <Shortage key={item.id} item={item} onOpen={onOpen} />)
                : <p className="muted">Всё на месте.</p>}
            </Panel>
            <Panel title="Чего не хватает">
              {unmet.map((target) => <Target key={target.id} target={target} items={items} changed={changed} onOpen={onOpen} />)}
              {targets.length && !unmet.length ? <p className="muted">По плану гардероба всё есть.</p> : null}
              {targets.length && missing.wishlist.length ? <div className="label sub-label">Из вишлиста</div> : null}
              {missing.wishlist.length ? missing.wishlist.slice(0, 5).map((item) => (
                <button type="button" className="line-btn" key={item.id} onClick={() => onOpen(item.id)}>
                  <span className="grow min0">
                    <span className="line-name">{item.name}</span>
                    <span className="line-sub label">{item.priority ? `приоритет · ${PRIORITIES[item.priority]}` : TYPES[item.type]}</span>
                  </span>
                  <span className="price">{costText(item.cost)}</span>
                </button>
              )) : targets.length ? null : <p className="muted">Вишлист пуст.</p>}
              {missing.wishlist.length > 5 ? <a className="more" href="#/wishlist">Весь вишлист: {itemsWord(missing.wishlist.length)}</a> : null}
            </Panel>
          </div>

          <div className="columns">
            <Panel title="По категориям">
              {types.length ? types.map((t) => (
                <div className="cat-row" key={t.type}>
                  <span className="cat-name">{t.label}</span>
                  <span className="cat-track" aria-hidden="true"><span className="cat-fill" style={{ width: `${(t.have / most) * 100}%` }} /></span>
                  <span className="cat-meta">{t.have} · {sumText(t)}</span>
                </div>
              )) : <p className="muted">Пока нет вещей в наличии.</p>}
            </Panel>
            <Panel title="Палитра">
              {summary.palette.length ? (
                <>
                  <PaletteBar palette={summary.palette} className="palette-bar" />
                  <div className="legend">
                    {summary.palette.map((p) => <span key={p.color}><Dot color={p.color} size={12} /> {p.color} · {p.count}</span>)}
                  </div>
                </>
              ) : <p className="muted">Укажи цвет у вещей — соберётся палитра.</p>}
            </Panel>
            <Panel title="Кот-риск">
              {summary.cat_risk.length ? (
                <div className="tags">
                  {summary.cat_risk.map((r) => <span className="tag" key={r.tag}>{r.tag} <span className="accent mono">{r.count}</span></span>)}
                </div>
              ) : <p className="muted">Теги задаются у каждой вещи.</p>}
            </Panel>
          </div>
        </>
      )}
    </>
  );
}
