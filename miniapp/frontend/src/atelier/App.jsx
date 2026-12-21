import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, loadAll } from "./api.js";
import {
  GROUPS, NO_FILTERS, SEASONS, TYPES, hasFilters, itemsWord, keepSeasonOn, matches, newItemIn, readSeasonOn, seasonOf,
  sectionTypes, sumText,
} from "./logic.js";
import ItemCard, { CardActions } from "./ItemCard.jsx";
import ItemForm from "./ItemForm.jsx";
import Guides from "./screens/Guides.jsx";
import Import from "./screens/Import.jsx";
import Items from "./screens/Items.jsx";
import Looks from "./screens/Looks.jsx";
import Overview from "./screens/Overview.jsx";
import Plan from "./screens/Plan.jsx";
import Profile from "./screens/Profile.jsx";
import Routines from "./screens/Routines.jsx";
import Wishlist from "./screens/Wishlist.jsx";
import Select, { choices } from "./Select.jsx";
import { Empty, ErrorNote, Field, Icon, Modal, PaletteBar, useMediaQuery } from "./ui.jsx";

const SIDE_NAV = [
  ["#/", "Обзор"], ["#/plan", "План"], ["#/items", "Вещи"], ["#/items/jewelry", GROUPS.jewelry.title], ["#/items/care", GROUPS.care.title],
  ["#/profile", "Профиль"], ["#/wishlist", "Вишлист"], ["#/looks", "Образы"], ["#/routines", "Рутины"], ["#/guides", "Гайды"],
];
const TABS = [
  ["overview", "#/", "Обзор"], ["items", "#/items", "Вещи"], ["looks", "#/looks", "Образы"],
  ["wishlist", "#/wishlist", "Вишлист"], ["profile", "#/profile", "Профиль"],
];
const SCREENS = ["overview", "plan", "items", "wishlist", "profile", "looks", "routines", "guides", "import"];
const IMPORT_VIEWS = ["coverage", "conflicts"];
const TAB_ICONS = { looks: "look" };
const TAB_OF = { routines: "looks", guides: "looks", import: "looks", plan: "overview" };   // on a phone the routines and guides live
                                                                         // next to the looks, the plan opens from the overview;
                                                                         // the import is off the menus and opens from the guides

/** The browser's storage, or null where even asking for it fails (some private modes). */
function storage() {
  try { return window.localStorage; } catch { return null; }
}

function readRoute() {
  const [screen, group] = window.location.hash.replace(/^#\/?/, "").split("/");
  return {
    screen: SCREENS.includes(screen) ? screen : "overview",
    group: screen === "items" && GROUPS[group] ? group : "",
    view: screen === "import" && IMPORT_VIEWS.includes(group) ? group : "",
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

function Filters({ filters, setFilters, types, riskTags, searchRef }) {
  const set = (key) => (e) => setFilters({ ...filters, [key]: e.target.value });
  const choose = (key) => (value) => setFilters({ ...filters, [key]: value });
  return (
    <div className="filters">
      <div className="label">Фильтры</div>
      <Field label="Поиск (/)"><input ref={searchRef} type="search" placeholder="название / бренд / тип" value={filters.q} onChange={set("q")} /></Field>
      <Select label="Тип" value={filters.type} onChange={choose("type")} placeholder="все" options={choices(Object.fromEntries(types.map((type) => [type, TYPES[type]])), "все")} />
      <div className="row">
        <Field label="Цена от"><input inputMode="decimal" value={filters.min} onChange={set("min")} /></Field>
        <Field label="Цена до"><input inputMode="decimal" value={filters.max} onChange={set("max")} /></Field>
      </div>
      {riskTags.length || filters.risk ? (
        <Select label="Кот-риск" value={filters.risk} onChange={choose("risk")} placeholder="любой"
          options={[{ value: "", label: "любой" }, { value: "-", label: "без риска" }, ...riskTags.map((tag) => ({ value: tag, label: tag }))]} />
      ) : null}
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
  const [seasonOn, setSeasonOnState] = useState(() => readSeasonOn(storage()));
  const setSeasonOn = (on) => { setSeasonOnState(on); keepSeasonOn(storage(), on); };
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
      if (e.key !== "/" || e.defaultPrevented || /INPUT|TEXTAREA/.test(e.target.tagName) || !searchRef.current) return;
      e.preventDefault();
      searchRef.current.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const { screen, group, view } = route;
  const listScreen = screen === "items" || screen === "wishlist";
  const pool = useMemo(() => {
    const all = data?.items || [];
    if (screen === "wishlist") return all.filter((i) => i.state === "wishlist");
    return all.filter((i) => sectionTypes(group).includes(i.type));
  }, [data, screen, group]);
  const types = screen === "items" ? sectionTypes(group) : Object.keys(TYPES);
  // a type chosen in one section does not empty the list of another
  const chosen = { ...filters, type: types.includes(filters.type) ? filters.type : "" };
  const active = { ...chosen, season: seasonOn ? seasonOf() : "" };
  const visible = pool.filter((i) => matches(i, active));
  const riskTags = useMemo(() => [...new Set((data?.items || []).flatMap((i) => i.cat_risk))].sort(), [data]);
  const materials = useMemo(() => [...new Set((data?.items || []).map((i) => i.material).filter(Boolean))], [data]);

  // on a wide screen the right column is never idle: the first visible item is shown
  const firstId = screen === "wishlist"
    ? [...visible].sort((a, b) => (a.priority || 9) - (b.priority || 9) || b.id - a.id)[0]?.id
    : (visible.find((i) => i.state === "owned" && (i.condition || "in_use") === "in_use") || visible[0])?.id;
  const known = selected !== null && [...(data?.items || []), ...(data?.rejected || [])].some((i) => i.id === selected);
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
  const cardView = openCard ? <ItemCard key={openCard.id} item={openCard} allItems={data.items} targets={data.summary.targets || []} materials={materials} changed={reload} onOpen={setSelected} /> : null;

  let content;
  if (failed) {
    content = <Empty title="Не получилось загрузить" action={<button type="button" className="btn btn-fill" onClick={reload}>Попробовать ещё раз</button>}>Проверь сеть.</Empty>;
  } else if (!data) {
    content = <p className="muted" role="status">Загружаю…</p>;
  } else if (screen === "overview") {
    content = <Overview summary={data.summary} items={data.items} changed={reload} onOpen={setSelected} onAdd={add} />;
  } else if (screen === "plan") {
    content = <Plan targets={data.summary.targets || []} items={data.items} changed={reload} onOpen={setSelected} />;
  } else if (screen === "items") {
    content = <Items key={group} items={visible} total={pool.length} group={group} filtered={hasFilters(chosen) || seasonOn}
      selectedId={shownId} onSelect={setSelected} onAdd={add} onReset={resetFilters} />;
  } else if (screen === "wishlist") {
    content = <Wishlist items={visible} total={pool.length} rejected={data.rejected.filter((i) => matches(i, active))}
      selectedId={shownId} onSelect={setSelected} onAdd={add} onReset={resetFilters} changed={reload} />;
  } else if (screen === "profile") {
    content = <Profile sections={data.profile} measureTypes={data.measureTypes} measurements={data.measurements} changed={reload} />;
  } else if (screen === "looks") {
    content = <Looks looks={data.looks} items={data.items} changed={reload} onOpen={setSelected} />;
  } else if (screen === "routines") {
    content = <Routines routines={data.routines} items={data.items} changed={reload} onOpen={setSelected} />;
  } else if (screen === "guides") {
    content = <Guides />;
  } else {
    content = <Import view={view} materials={materials} changed={reload} onOpen={setSelected} />;
  }

  const summary = data?.summary;
  const showsColumn = desktop && listScreen;
  const hash = screen === "overview" ? "#/" : `#/${screen}${group ? `/${group}` : ""}`;   // the import views share one nav entry
  return (
    <div className={showsColumn ? "app with-card" : "app"}>
      {desktop ? (
        <aside className="side">
          <div className="brand">
            <div className="brand-mark" lang="en">Kai Lark</div>
            <div className="brand-name">Ателье</div>
            <div className="label accent">гардероб · уход · образ</div>
            <div className="mono brand-stat">{summary ? `${itemsWord(summary.owned.count)} · ${sumText(summary.owned)}` : "…"}</div>
            <div className="meta">вишлист · {summary ? sumText(summary.wishlist) : "…"}</div>
            <PaletteBar palette={summary?.palette} className="palette-strip" />
          </div>
          <SeasonSwitch on={seasonOn} onToggle={() => setSeasonOn(!seasonOn)} />
          {/* on a list screen the search comes before the menu, so it is on screen without scrolling the side panel */}
          {listScreen ? <Filters filters={chosen} setFilters={setFilters} types={types} riskTags={riskTags} searchRef={searchRef} /> : null}
          <nav aria-label="Разделы" className="side-nav">
            {SIDE_NAV.map(([href, label]) => <a key={href} href={href} aria-current={href === hash ? "page" : undefined}>{label}</a>)}
          </nav>
        </aside>
      ) : null}

      <main>
        <ErrorNote>{notice}</ErrorNote>
        {content}
      </main>

      {showsColumn ? (
        <aside className="card-col" aria-label="Карточка вещи">
          {cardView || <p className="muted">{shownId ? "Загружаю…" : "Здесь появится карточка выбранной вещи."}</p>}
          {openCard ? <CardActions item={openCard} onEdit={edit} changed={reload} onDeleted={deleted} /> : null}
        </aside>
      ) : null}

      {!desktop ? (
        <div className="dock">
          {data && !failed && (listScreen || screen === "overview") ? (
            <div className="dock-actions">
              {listScreen ? (
                <button type="button" className="btn btn-line" onClick={() => setFiltersOpen(true)}>
                  <Icon name="filter" size={20} /> Фильтры{hasFilters(chosen) || seasonOn ? " ·" : ""}
                </button>
              ) : null}
              <button type="button" className="btn btn-fill grow" onClick={() => add(screen === "wishlist" ? { state: "wishlist" } : newItemIn(group))}>
                <Icon name="plus" size={20} /> {screen === "wishlist" ? "В вишлист" : "Добавить вещь"}
              </button>
            </div>
          ) : null}
          <nav aria-label="Разделы" className="tabbar">
            {TABS.map(([code, href, label]) => (
              <a key={code} href={href} aria-current={(TAB_OF[screen] || screen) === code ? "page" : undefined}><Icon name={TAB_ICONS[code] || code} /><span>{label}</span></a>
            ))}
          </nav>
        </div>
      ) : null}

      {!showsColumn && selected !== null ? (
        <Modal variant="sheet" title="Карточка вещи" onClose={() => setSelected(null)} footer={openCard ? <CardActions item={openCard} onEdit={edit} changed={reload} onDeleted={deleted} /> : null}>
          {cardView || <p className="muted">Загружаю…</p>}
        </Modal>
      ) : null}
      {filtersOpen ? (
        <Modal variant="sheet" title="Фильтры" onClose={() => setFiltersOpen(false)}
          footer={<button type="button" className="btn btn-fill grow" onClick={() => setFiltersOpen(false)}>Показать: {visible.length}</button>}>
          <SeasonSwitch on={seasonOn} onToggle={() => setSeasonOn(!seasonOn)} />
          <Filters filters={chosen} setFilters={setFilters} types={types} riskTags={riskTags} />
        </Modal>
      ) : null}
      {form ? (
        <ItemForm item={form.item} defaults={form.defaults} riskTags={riskTags} materials={materials} onClose={() => setForm(null)} onSaved={saved} onDeleted={deleted}
          onOpenItem={(id) => { setForm(null); setSelected(id); }} />
      ) : null}
    </div>
  );
}
