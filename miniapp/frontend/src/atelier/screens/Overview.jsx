import React from "react";
import { AVAILABILITY, PRIORITIES, TYPES, costText, itemsWord, money, pagesOf, sumText } from "../logic.js";
import { Dot, Empty, Icon, PageTitle, PaletteBar, SectionTitle, SubNav } from "../ui.jsx";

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

// the capsule: what the overview offers to buy next; care, hygiene and perfume are bought as they run out
const CAPSULE = new Set(["clothing", "shoes", "accessory", "jewelry"]);

/** One plan point in a line: what, how many are missing, and the first thing waiting for it in the wishlist. */
export function Gap({ target }) {
  const name = target.spec ? `${target.category}: ${target.spec}` : target.category;
  const next = target.buy?.[0];
  return (
    <a className="line-btn" href="#/wishlist">
      <span className="grow min0">
        <span className="line-name">{name}</span>
        {next ? <span className="line-sub">купить: {next.name}</span> : null}
      </span>
      <span className="badge">нет {target.target_qty - target.have} из {target.target_qty}</span>
    </a>
  );
}

export default function Overview({ summary, onOpen, onAdd }) {
  const { owned, wishlist, missing } = summary;
  const date = new Intl.DateTimeFormat("ru-RU", { weekday: "short", day: "numeric", month: "long" }).format(new Date());
  const shortage = [...missing.out, ...missing.running_low];
  // on discard or for sale: still hers, counted apart from the wardrobe (#451)
  const going = (owned.discard || 0) + (owned.selling || 0);
  const types = summary.by_type.filter((t) => t.have);
  const most = Math.max(1, ...types.map((t) => t.have));
  const targets = summary.targets || [];
  const unmet = targets.filter((t) => t.have < t.target_qty);
  const toBuy = missing.wishlist.filter((item) => CAPSULE.has(item.type));
  const nothing = !summary.total && !summary.archived && !targets.length;

  return (
    <>
      <PageTitle over={date.replace(",", " ·")}
        action={<button type="button" className="btn btn-fill only-desktop" onClick={() => onAdd({})}><Icon name="plus" size={18} /> Добавить вещь</button>}>
        Сводка
      </PageTitle>
      <SubNav label="Я" pages={pagesOf("me")} current="summary" />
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
            <Metric label="Вещей" value={owned.count}
              note={`носится ${owned.in_use} · в починке ${owned.repair}${going ? ` · уходят ${going}` : ""}`} />
            <Metric label="Стоимость гардероба" value={sumText(owned, true)}
              note={owned.priced ? `цена есть у ${owned.priced} из ${owned.count} · в среднем ${money(Math.round(owned.cost / owned.priced))}` : "цены не заполнены"} />
            <Metric label="Докупить" accent value={shortage.length}
              note={shortage.length ? `закончилось ${missing.out.length} · заканчивается ${missing.running_low.length}` : "всё на месте"} />
            <Metric label="Вишлист" value={wishlist.count} note={`${sumText(wishlist)} · в приоритете\u00a0${wishlist.top_priority}`} />
          </section>

          <div className="columns">
            <Panel title="Докупить">
              {shortage.length ? shortage.map((item) => <Shortage key={item.id} item={item} onOpen={onOpen} />)
                : <p className="muted">Всё на месте.</p>}
            </Panel>
            <Panel title="Чего не хватает">
              {unmet.slice(0, 6).map((target) => <Gap key={target.id} target={target} />)}
              {targets.length && !unmet.length ? <p className="muted">По плану гардероба всё есть.</p> : null}
              <a className="more" href="#/wishlist">{!targets.length ? "Составить план гардероба"
                : unmet.length > 6 ? `Весь план: ещё ${unmet.length - 6}` : "Весь план"}</a>
              {targets.length && toBuy.length ? <div className="label sub-label">Купить следующим</div> : null}
              {toBuy.length ? toBuy.slice(0, 5).map((item) => (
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
                    {summary.palette.map((p) => <span key={p.code || "none"}><Dot hex={p.hex} size={12} /> {p.label} · {p.count}</span>)}
                  </div>
                </>
              ) : <p className="muted">Выбери цвет у вещей, и соберётся палитра.</p>}
            </Panel>
            {summary.cat_risk.length ? (
              <Panel title="Кот-риск">
                <div className="tags">
                  {summary.cat_risk.map((r) => <span className="tag" key={r.tag}>{r.tag} <span className="accent mono">{r.count}</span></span>)}
                </div>
              </Panel>
            ) : null}
          </div>
        </>
      )}
    </>
  );
}
