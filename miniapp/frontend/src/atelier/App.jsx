import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, loadAll } from "./api.js";
import {
  GROUPS, NO_FILTERS, SEASONS, TYPES, hasFilters, itemsWord, matches, money, seasonOf,
} from "./logic.js";
import ItemCard, { CardActions } from "./ItemCard.jsx";
import ItemForm from "./ItemForm.jsx";
import Items from "./screens/Items.jsx";
import Overview from "./screens/Overview.jsx";
import Profile from "./screens/Profile.jsx";
import Wishlist from "./screens/Wishlist.jsx";
import { Empty, ErrorNote, Field, Icon, Modal, PageTitle, useMediaQuery } from "./ui.jsx";

const SIDE_NAV = [
  ["#/", "Обзор"], ["#/items", "Вещи"], ["#/items/jewelry", GROUPS.jewelry.title], ["#/items/care", GROUPS.care.title],
  ["#/profile", "Профиль"], ["#/wishlist", "Вишлист"], ["#/look", "Лук"],
];
const TABS = [
  ["overview", "#/", "Обзор"], ["items", "#/items", "Вещи"], ["look", "#/look", "Лук"],
  ["wishlist", "#/wishlist", "Вишлист"], ["profile", "#/profile", "Профиль"],
];
const SCREENS = ["overview", "items", "wishlist", "profile", "look"];

function readRoute() {
  const [screen, group] = window.location.hash.replace(/^#\/?/, "").split("/");
  return {
    screen: SCREENS.includes(screen) ? screen : "overview",
    group: screen === "items" && GROUPS[group] ? group : "",
  };
}

function SeasonSwitch({ on, onToggle }) {
  const season = SEASONS[seasonOf()];
  return (
    <button type="button" className="season" role="switch" aria-checked={on} onClick={onToggle}>
      <span className={on ? "switch on" : "switch"} aria-hidden="true"><span /></span>
      <span>
        <span className="label accent">сезон: {season}</span>
        <span className="meta">{on ? "только вещи этого сезона" : "показываю все вещи"}</span>
      </span>
    </button>
  );
}

function Filters({ filters, setFilters, riskTags, searchRef }) {
  const set = (key) => (e) => setFilters({ ...filters, [key]: e.target.value });
  return (
    <div className="filters">
      <div className="label">Фильтры</div>
      <Field label="Поиск (/)"><input ref={searchRef} type="search" placeholder="название / бренд / тип" value={filters.q} onChange={set("q")} /></Field>
      <Field label="Тип">
        <select value={filters.type} onChange={set("type")}>
          <option value="">все</option>
          {Object.entries(TYPES).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
        </select>
      </Field>
      <div className="row">
        <Field label="Цена от"><input inputMode="decimal" value={filters.min} onChange={set("min")} /></Field>
        <Field label="Цена до"><input inputMode="decimal" value={filters.max} onChange={set("max")} /></Field>
      </div>
      <Field label="Кот-риск">
        <select value={filters.risk} onChange={set("risk")}>
          <option value="">любой</option>
          <option value="-">без риска</option>
          {riskTags.map((tag) => <option key={tag} value={tag}>{tag}</option>)}
        </select>
      </Field>
      {hasFilters(filters) ? <button type="button" className="btn btn-quiet" onClick={() => setFilters(NO_FILTERS)}>Сбросить</button> : null}
    </div>
  );
}

export default function App() {
  const desktop = useMediaQuery("(min-width: 1100px)");
  const [route, setRoute] = useState(readRoute);
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [notice, setNotice] = useState("");
  const [filters, setFilters] = useState(NO_FILTERS);
  const [seasonOn, setSeasonOn] = useState(false);
  const [selected, setSelected] = useState(null);
  const [card, setCard] = useState(null);
  const [form, setForm] = useState(null);                // {item} to edit, {defaults} to create
  const [filtersOpen, setFiltersOpen] = useState(false);
  const searchRef = useRef(null);

  const reload = useCallback(async () => {
    try { setData(await loadAll()); setFailed(false); } catch { setFailed(true); }
  }, []);
  useEffect(() => { reload(); }, [reload]);

  useEffect(() => {
    const update = () => { setRoute(readRoute()); setSelected(null); setNotice(""); window.scrollTo(0, 0); };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== "/" || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || !searchRef.current) return;
      e.preventDefault();
      searchRef.current.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const { screen, group } = route;
  const listScreen = screen === "items" || screen === "wishlist";
  const pool = useMemo(() => {
    const all = data?.items || [];
    if (screen === "wishlist") return all.filter((i) => i.state === "wishlist");
    return group ? all.filter((i) => GROUPS[group].types.includes(i.type)) : all;
  }, [data, screen, group]);
  const active = { ...filters, season: seasonOn ? seasonOf() : "" };
  const visible = pool.filter((i) => matches(i, active));
  const riskTags = useMemo(() => [...new Set((data?.items || []).flatMap((i) => i.cat_risk))].sort(), [data]);

  // on a wide screen the right column is never idle: the first visible item is shown
  const firstId = screen === "wishlist"
    ? [...visible].sort((a, b) => (a.priority || 9) - (b.priority || 9) || b.id - a.id)[0]?.id
    : (visible.find((i) => i.state === "owned" && (i.condition || "in_use") === "in_use") || visible[0])?.id;
  const known = selected !== null && (data?.items || []).some((i) => i.id === selected);
  const shownId = known ? selected : (desktop && listScreen ? firstId ?? null : null);

  useEffect(() => {
    if (shownId === null || shownId === undefined) { setCard(null); return undefined; }
    let alive = true;
    api(`/items/${shownId}`).then((item) => { if (alive) setCard(item); }).catch(() => { if (alive) setCard(null); });
    return () => { alive = false; };
  }, [shownId, data]);
  const openCard = card && card.id === shownId ? card : null;

  const add = (defaults) => setForm({ defaults });
  const edit = () => setForm({ item: openCard });
  const resetFilters = () => { setFilters(NO_FILTERS); setSeasonOn(false); };
  const saved = async (id, warning) => { setForm(null); setNotice(warning || ""); await reload(); setSelected(id); };
  const deleted = async () => { setForm(null); setSelected(null); await reload(); };
  const cardView = openCard ? <ItemCard key={openCard.id} item={openCard} allItems={data.items} changed={reload} onOpen={setSelected} /> : null;

  let content;
  if (failed) {
    content = <Empty title="Не получилось загрузить" action={<button type="button" className="btn btn-fill" onClick={reload}>Попробовать ещё раз</button>}>Проверь сеть.</Empty>;
  } else if (!data) {
    content = <p className="muted" role="status">Загружаю…</p>;
  } else if (screen === "overview") {
    content = <Overview summary={data.summary} onOpen={setSelected} onAdd={add} />;
  } else if (screen === "items") {
    content = <Items key={group} items={visible} total={pool.length} group={group} filtered={hasFilters(filters) || seasonOn}
      selectedId={shownId} onSelect={setSelected} onAdd={add} onReset={resetFilters} />;
  } else if (screen === "wishlist") {
    content = <Wishlist items={visible} total={pool.length} selectedId={shownId} onSelect={setSelected} onAdd={add} onReset={resetFilters} />;
  } else if (screen === "profile") {
    content = <Profile sections={data.profile} measurements={data.measurements} changed={reload} />;
  } else {
    content = (
      <>
        <PageTitle>Лук</PageTitle>
        <Empty title="Лук появится позже">Сначала нужен журнал «надела», из него будут собираться образы.</Empty>
      </>
    );
  }

  const summary = data?.summary;
  const showsColumn = desktop && listScreen;
  const hash = screen === "overview" ? "#/" : `#/${screen}${group ? `/${group}` : ""}`;
  return (
    <div className={showsColumn ? "app with-card" : "app"}>
      {desktop ? (
        <aside className="side">
          <div className="brand">
            <svg width="170" height="170" viewBox="0 0 170 170" fill="none" aria-hidden="true">
              <circle cx="85" cy="85" r="80" /><circle cx="85" cy="85" r="52" /><circle cx="85" cy="85" r="24" /><path d="M85 5v160M5 85h160" />
            </svg>
            <div className="brand-name">Ателье</div>
            <div className="label accent">гардероб · уход · образ</div>
            <div className="mono brand-stat">{summary ? `${itemsWord(summary.owned.count)} · ${money(summary.owned.cost)}` : "…"}</div>
            <div className="meta">вишлист · {summary ? money(summary.wishlist.cost) : "…"}</div>
          </div>
          <SeasonSwitch on={seasonOn} onToggle={() => setSeasonOn(!seasonOn)} />
          <nav aria-label="Разделы" className="side-nav">
            {SIDE_NAV.map(([href, label]) => <a key={href} href={href} aria-current={href === hash ? "page" : undefined}>{label}</a>)}
          </nav>
          {listScreen ? <Filters filters={filters} setFilters={setFilters} riskTags={riskTags} searchRef={searchRef} /> : null}
        </aside>
      ) : null}

      <main>
        <ErrorNote>{notice}</ErrorNote>
        {content}
      </main>

      {showsColumn ? (
        <aside className="card-col" aria-label="Карточка вещи">
          {cardView || <p className="muted">{shownId ? "Загружаю…" : "Здесь появится карточка выбранной вещи."}</p>}
          {openCard ? <CardActions onEdit={edit} /> : null}
        </aside>
      ) : null}

      {!desktop ? (
        <div className="dock">
          {data && !failed && (listScreen || screen === "overview") ? (
            <div className="dock-actions">
              {listScreen ? (
                <button type="button" className="btn btn-line" onClick={() => setFiltersOpen(true)}>
                  <Icon name="filter" size={20} /> Фильтры{hasFilters(filters) || seasonOn ? " ·" : ""}
                </button>
              ) : null}
              <button type="button" className="btn btn-fill grow" onClick={() => add(screen === "wishlist" ? { state: "wishlist" } : {})}>
                <Icon name="plus" size={20} /> {screen === "wishlist" ? "В вишлист" : "Добавить вещь"}
              </button>
            </div>
          ) : null}
          <nav aria-label="Разделы" className="tabbar">
            {TABS.map(([code, href, label]) => (
              <a key={code} href={href} aria-current={screen === code ? "page" : undefined}><Icon name={code} /><span>{label}</span></a>
            ))}
          </nav>
        </div>
      ) : null}

      {!desktop && selected !== null ? (
        <Modal variant="sheet" title="Карточка вещи" onClose={() => setSelected(null)} footer={openCard ? <CardActions onEdit={edit} /> : null}>
          {cardView || <p className="muted">Загружаю…</p>}
        </Modal>
      ) : null}
      {filtersOpen ? (
        <Modal variant="sheet" title="Фильтры" onClose={() => setFiltersOpen(false)}
          footer={<button type="button" className="btn btn-fill grow" onClick={() => setFiltersOpen(false)}>Показать: {visible.length}</button>}>
          <SeasonSwitch on={seasonOn} onToggle={() => setSeasonOn(!seasonOn)} />
          <Filters filters={filters} setFilters={setFilters} riskTags={riskTags} />
        </Modal>
      ) : null}
      {form ? (
        <ItemForm item={form.item} defaults={form.defaults} riskTags={riskTags} onClose={() => setForm(null)} onSaved={saved} onDeleted={deleted} />
      ) : null}
    </div>
  );
}
