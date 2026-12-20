import React, { useCallback, useEffect, useState } from "react";
import { api, loadImport } from "../api.js";
import {
  IMPORT_STATUSES, ORIGINS, TARGETS, TARGET_FIELDS, commitError, draftFields, draftTitle, enumFor, similarText,
  fieldLabel, linesOf, listFor, listOptions, payloadFromFields, plural, retargetFields, showValue, CURRENCIES, OFFERS, STATES,
  draftState, isThing, placeThing,
} from "../logic.js";
import Material from "../Material.jsx";
import Offers from "../Offers.jsx";
import Select, { choices } from "../Select.jsx";
import { ConfirmButton, Empty, ErrorNote, Field, Modal, PageTitle, SectionTitle } from "../ui.jsx";

const PAGE = 100;
const NO_FILTER = { source: "", target: "", status: "open" };
const OPEN = ["pending", "approved", "rejected"];
const priorityLabel = (priority) => (priority === 1 ? "актуальный" : "старый");
const fragmentsWord = (n) => `${n} ${plural(n, "фрагмент", "фрагмента", "фрагментов")}`;

function SourceText({ id, onClose }) {
  const [source, setSource] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => { api(`/sources/${id}`).then(setSource).catch((e) => setError(e.message)); }, [id]);
  return (
    <Modal title={source ? source.title : "Документ"} onClose={onClose}>
      <ErrorNote>{error}</ErrorNote>
      {source ? (
        <>
          {source.location ? <div className="meta break">{source.location}</div> : null}
          <pre className="source-text">{source.raw_text}</pre>
        </>
      ) : <p className="muted">Загружаю…</p>}
    </Modal>
  );
}

function Editor({ row, materials, onSaved, onShowSource }) {
  const [target, setTarget] = useState(row.target_type);
  const [notes, setNotes] = useState(row.notes || "");
  const [fields, setFields] = useState(() => draftFields(row.payload));
  const [error, setError] = useState("");
  const thing = isThing(target);
  const missing = Object.keys(TARGET_FIELDS[target] || {})
    .filter((key) => !(thing && key === "state") && !fields.some((f) => f.key === key));
  const { wishlist: _, ...kinds } = TARGETS;          // the wishlist is chosen in «Где она», not here
  const place = (state) => {
    const next = placeThing(target, fields, state);
    setTarget(next.target);
    setFields(next.fields);
  };

  async function save(status) {
    // what is shown is what is saved: an old pair such as "wishlist target, owned state" is made to agree
    const shown = thing ? placeThing(target, fields, draftState(target, fields)) : { target, fields };
    const { payload, error: problem } = payloadFromFields(shown.fields);
    if (problem) return setError(problem);
    try {
      await api(`/import/staging/${row.id}`, {
        method: "PATCH",
        body: { target_type: shown.target, notes: notes.trim() || null, payload, ...(status ? { status } : {}) },
      });
      setError("");
      await onSaved();
    } catch (err) { setError(err.message); }
    return undefined;
  }
  return (
    <form className="inline-form draft-editor" aria-label="Правка черновика" onSubmit={(e) => { e.preventDefault(); save(); }} noValidate>
      <Select label="Куда записать" value={thing ? "item" : target} options={choices(kinds)}
        onChange={(next) => {
          if (thing && next === "item") return;
          setTarget(next);
          setFields((old) => retargetFields(old, next));
        }} />
      {thing ? <Select label="Где она" value={draftState(target, fields)} onChange={place} options={choices(STATES)} /> : null}
      {fields.map((field, index) => {
        const write = (text) => setFields(fields.map((f, i) => (i === index ? { ...f, text } : f)));
        const change = (e) => write(e.target.value);
        if (thing && field.key === "state") return null;
        const codes = enumFor(field.key, target);
        if (codes) {
          // a code the list does not know stays visible, so it can be corrected
          const unknown = field.text && !codes[field.text] ? [{ value: field.text, label: `${field.text} — нет в списке` }] : [];
          return (
            <Select key={field.key} label={fieldLabel(field.key, target)} value={field.text} onChange={write}
              placeholder="не выбрано" options={[...unknown, ...choices(codes)]} />
          );
        }
        const several = listFor(field.key, target);
        if (several && field.kind === "lines") {
          const values = linesOf(field.text);
          return (
            <Select key={field.key} label={fieldLabel(field.key, target)} multiple value={values} placeholder="не выбрано"
              onChange={(next) => write(next.join("\n"))} options={listOptions(field.key, several, values)} />
          );
        }
        if (field.key === "material" && (target === "item" || target === "wishlist")) {
          return <Material key={field.key} value={field.text} known={materials} onChange={write} />;
        }
        if (field.kind === "json" && OFFERS.includes(field.key)) {
          return <Offers key={field.key} label={fieldLabel(field.key, target)} text={field.text} onChange={write} />;
        }
        const area = field.kind === "long" || field.kind === "lines" || field.kind === "json";
        // a price always shows its currency, rubles until another is chosen
        const currency = field.key === "purchase_price" && !fields.some((f) => f.key === "currency") ? (
          <Select key="currency-of-price" label="Валюта" value="RUB" options={choices(CURRENCIES)}
            onChange={(code) => setFields([...fields, { key: "currency", kind: "text", text: code }])} />
        ) : null;
        const input = (
          <Field key={field.key} label={fieldLabel(field.key, target)} wide={area}
            hint={field.kind === "lines" ? "по одному в строке" : field.kind === "json" ? "список в формате JSON" : undefined}>
            {area
              ? <textarea rows={Math.min(10, Math.max(2, field.text.split("\n").length))} value={field.text} onChange={change} className={field.kind === "json" ? "mono" : ""} />
              : <input value={field.text} onChange={change} inputMode={field.kind === "number" ? "decimal" : undefined} />}
          </Field>
        );
        return currency ? <React.Fragment key={field.key}>{input}{currency}</React.Fragment> : input;
      })}
      {missing.length ? (
        <Select label="Добавить поле" wide value="" placeholder="+ поле…" options={missing.map((key) => ({ value: key, label: fieldLabel(key, target) }))}
          onChange={(key) => setFields([...fields, { key, kind: TARGET_FIELDS[target][key], text: "" }])} />
      ) : null}
      <Field label="Пометка" wide><input value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      <ErrorNote>{error}</ErrorNote>
      <div className="row">
        <button type="submit" className="btn btn-line">Сохранить</button>
        {target !== "unmapped" ? <button type="button" className="btn btn-fill" onClick={() => save("approved")}>Одобрить</button> : null}
        <button type="button" className="btn btn-quiet" onClick={() => save("rejected")}>Отклонить</button>
        <button type="button" className="btn btn-quiet" onClick={() => onShowSource(row.source_id)}>Документ</button>
      </div>
    </form>
  );
}

function Drafts({ data, materials, filters, setFilters, reload, changed, onShowSource }) {
  const [picked, setPicked] = useState(() => new Set());
  const [open, setOpen] = useState(null);
  const [limit, setLimit] = useState(PAGE);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const titles = new Map(data.sources.map((s) => [s.id, s.title]));
  const rows = data.rows.filter((r) => (!filters.source || String(r.source_id) === filters.source)
    && (!filters.target || r.target_type === filters.target)
    && (!filters.status || (filters.status === "open" ? OPEN.includes(r.status) : r.status === filters.status)));
  const editable = rows.filter((r) => OPEN.includes(r.status));
  const chosen = editable.filter((r) => picked.has(r.id)).map((r) => r.id);
  const approved = rows.filter((r) => r.status === "approved").map((r) => r.id);
  const choose = (key) => (value) => { setFilters({ ...filters, [key]: value }); setPicked(new Set()); setLimit(PAGE); };

  async function run(call) {
    setBusy(true);
    setError("");
    setNote("");
    try { await call(); } catch (err) { setError(err.message); }
    setBusy(false);
  }
  const bulk = (status) => run(async () => {
    const result = await api("/import/status", { method: "POST", body: { ids: chosen, status } });
    setPicked(new Set());
    if (result.skipped) setNote(`Пропущено: ${result.skipped} — сначала выбери им тип`);
    await reload();
  });
  const commit = () => run(async () => {
    const result = await api("/import/commit", { method: "POST", body: { ids: approved } });
    setNote(`Записано: ${result.committed} · в конфликты: ${result.legacy} · с ошибкой: ${result.failed.length}`);
    await Promise.all([reload(), changed()]);
  });
  const toggle = (id) => setPicked((old) => {
    const next = new Set(old);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  return (
    <>
      <div className="import-filters">
        <Select label="Источник" value={filters.source} onChange={choose("source")} placeholder="все"
          options={[{ value: "", label: "все" }, ...data.sources.map((s) => ({ value: String(s.id), label: s.title }))]} />
        <Select label="Куда" value={filters.target} onChange={choose("target")} placeholder="всё" options={choices(TARGETS, "всё")} />
        <Select label="Статус" value={filters.status} onChange={choose("status")} placeholder="все"
          options={[{ value: "open", label: "в работе" }, ...choices(IMPORT_STATUSES, "все")]} />
      </div>
      <div className="bulk">
        <label className="check-all">
          <input type="checkbox" checked={editable.length > 0 && chosen.length === editable.length} disabled={!editable.length}
            onChange={(e) => setPicked(new Set(e.target.checked ? editable.map((r) => r.id) : []))} />
          <span>Все ({editable.length})</span>
        </label>
        <button type="button" className="btn btn-line" disabled={!chosen.length || busy} onClick={() => bulk("approved")}>Одобрить{chosen.length ? ` ${chosen.length}` : ""}</button>
        <button type="button" className="btn btn-quiet" disabled={!chosen.length || busy} onClick={() => bulk("rejected")}>Отклонить</button>
        <button type="button" className="btn btn-quiet" disabled={!chosen.length || busy} onClick={() => bulk("pending")}>Вернуть</button>
        {approved.length ? (
          <ConfirmButton className="btn btn-fill commit" confirm={`Точно записать ${approved.length}?`} onConfirm={commit}>
            Записать одобренные ({approved.length})
          </ConfirmButton>
        ) : null}
      </div>
      {note ? <p className="notice" role="status">{note}</p> : null}
      <ErrorNote>{error}</ErrorNote>
      {rows.length === 0 ? <p className="muted">По этим фильтрам черновиков нет.</p> : null}
      <ul className="drafts">
        {rows.slice(0, limit).map((row) => (
          <li className="draft" key={row.id}>
            <div className="draft-line">
              {OPEN.includes(row.status)
                ? <label className="draft-check"><input type="checkbox" checked={picked.has(row.id)} onChange={() => toggle(row.id)} /><span className="sr-only">Выбрать «{draftTitle(row)}»</span></label>
                : <span className="draft-check" aria-hidden="true" />}
              <button type="button" className="line-btn" aria-expanded={open === row.id} disabled={!OPEN.includes(row.status)}
                onClick={() => setOpen(open === row.id ? null : row.id)}>
                <span className="grow min0">
                  <span className="line-name">{draftTitle(row)}</span>
                  <span className="meta">{[TARGETS[row.target_type], titles.get(row.source_id), row.source_ref].filter(Boolean).join(" · ")}</span>
                  {row.error ? <span className="draft-error">Не записалось: {commitError(row.error)}</span> : null}
                  {row.similar?.length ? <span className="meta accent">похожее уже есть: {similarText(row.similar)}</span> : null}
                </span>
                {row.trust === "needs_check" ? <span className="badge">проверить</span> : null}
                <span className={`badge status-draft-${row.status}`}>{IMPORT_STATUSES[row.status]}</span>
              </button>
            </div>
            {open === row.id ? (
              <Editor key={row.updated_at} row={row} materials={materials} onShowSource={onShowSource}
                onSaved={async () => { setOpen(null); await reload(); }} />
            ) : null}
          </li>
        ))}
      </ul>
      {rows.length > limit ? <button type="button" className="btn btn-line" onClick={() => setLimit(limit + PAGE)}>Показать ещё ({rows.length - limit})</button> : null}
    </>
  );
}

function Coverage({ report, onReview, onShowSource }) {
  return (
    <>
      {report.unmapped ? (
        <p className="warning" role="alert">
          Без места: {fragmentsWord(report.unmapped)}. Это не попадёт в Ателье, пока не выберешь тип или не отклонишь.
        </p>
      ) : <p className="notice">Всё разобранное имеет своё место.</p>}
      <div className="coverage">
        {report.sources.map((source) => (
          <section className="panel" key={source.id}>
            <SectionTitle>{source.title}</SectionTitle>
            <div className="meta">{ORIGINS[source.origin]} · {priorityLabel(source.priority)} · {fragmentsWord(source.fragments)}</div>
            <div className="tags">
              {Object.entries(source.by_target).map(([target, count]) => <span className="tag" key={target}>{TARGETS[target]}: {count}</span>)}
            </div>
            <div className="meta">{Object.entries(source.by_status).map(([status, count]) => `${IMPORT_STATUSES[status]}: ${count}`).join(" · ")}</div>
            {source.unmapped ? (
              <button type="button" className="btn btn-fill" onClick={() => onReview({ source: String(source.id), target: "unmapped", status: "open" })}>
                Разобрать без места: {source.unmapped}
              </button>
            ) : null}
            <button type="button" className="btn btn-quiet" onClick={() => onShowSource(source.id)}>Документ целиком</button>
          </section>
        ))}
      </div>
    </>
  );
}

function Conflicts({ conflicts, onOpen }) {
  if (!conflicts.length) return <Empty title="Конфликтов нет">Сюда попадают версии, которые уступили более актуальной записи.</Empty>;
  return (
    <div className="coverage">
      {conflicts.map((conflict) => (
        <section className="panel conflict" key={conflict.id}>
          <SectionTitle>{conflict.title}</SectionTitle>
          <div className="meta">{TARGETS[conflict.target_type]} · старая версия из «{conflict.source_title}», {priorityLabel(conflict.source_priority)}{conflict.source_ref ? ` · ${conflict.source_ref}` : ""}</div>
          {conflict.fields.every((f) => f.field === "trust") ? <p className="muted">Расхождений нет: то же самое, что записано.</p> : (
            <dl className="diff">
              {conflict.fields.filter((f) => f.field !== "trust").map((f) => (
                <div key={f.field}>
                  <dt className="label">{fieldLabel(f.field, conflict.target_type)}</dt>
                  <dd><span className="meta">сейчас</span> {showValue(f.current, f.field, conflict.target_type)}</dd>
                  <dd className="old"><span className="meta">было / в старом</span> {showValue(f.legacy, f.field, conflict.target_type)}</dd>
                </div>
              ))}
            </dl>
          )}
          {!conflict.exists ? <p className="muted">Текущей записи больше нет.</p> : null}
          {conflict.exists && ["item", "wishlist"].includes(conflict.target_type)
            ? <button type="button" className="btn btn-line" onClick={() => onOpen(conflict.legacy_of)}>Открыть вещь</button> : null}
        </section>
      ))}
    </div>
  );
}

/** Drafts loaded by scripts/obraz_import.py: review, commit, coverage and conflicts. */
export default function Import({ view, materials, changed, onOpen }) {
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [filters, setFilters] = useState(NO_FILTER);
  const [source, setSource] = useState(null);
  const reload = useCallback(async () => {
    try { setData(await loadImport()); setFailed(false); } catch { setFailed(true); }
  }, []);
  useEffect(() => { reload(); }, [reload, view]);

  const tabs = [["", "Черновики"], ["coverage", "Покрытие"], ["conflicts", "Конфликты"]];
  let content;
  if (failed) content = <Empty title="Не получилось загрузить" action={<button type="button" className="btn btn-fill" onClick={reload}>Попробовать ещё раз</button>}>Проверь сеть.</Empty>;
  else if (!data) content = <p className="muted" role="status">Загружаю…</p>;
  else if (view === "conflicts") content = <Conflicts conflicts={data.conflicts} onOpen={onOpen} />;
  else if (!data.sources.length) content = <Empty title="Черновиков пока нет">Они появляются после запуска загрузчика scripts/obraz_import.py. Здесь ты проверяешь их и записываешь в Ателье.</Empty>;
  else if (view === "coverage") content = <Coverage report={data.coverage} onShowSource={setSource} onReview={(next) => { setFilters(next); window.location.hash = "#/import"; }} />;
  else content = <Drafts materials={materials} data={data} filters={filters} setFilters={setFilters} reload={reload} changed={changed} onShowSource={setSource} />;

  return (
    <>
      <PageTitle>Импорт</PageTitle>
      <nav className="segments" aria-label="Разделы импорта">
        {tabs.map(([code, label]) => (
          <a key={code} href={code ? `#/import/${code}` : "#/import"} aria-current={view === code ? "page" : undefined}>
            {label}
            {code === "conflicts" && data?.conflicts.length ? ` · ${data.conflicts.length}` : ""}
            {code === "coverage" && data?.coverage.unmapped ? ` · ! ${data.coverage.unmapped}` : ""}
          </a>
        ))}
      </nav>
      {content}
      {source ? <SourceText id={source} onClose={() => setSource(null)} /> : null}
    </>
  );
}
