import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { SERVICE_KINDS, SERVICE_STATUSES, day, guideGroups, isHttpUrl, mdBlocks, pagesOf, plural } from "../logic.js";
import { Empty, ErrorNote, Icon, PageTitle, SectionTitle, SubNav } from "../ui.jsx";

function Runs({ runs }) {
  return runs.map((run, i) => (run.bold ? <strong key={i}>{run.text}</strong> : <React.Fragment key={i}>{run.text}</React.Fragment>));
}

/** A guide's text as plain elements: headings, paragraphs, lists and tables (scrolling sideways on a phone). No HTML
 * is made from it. */
function GuideText({ markdown }) {
  return (
    <div className="guide-text">
      {mdBlocks(markdown).map((block, index) => {
        const key = `${block.kind}-${index}`;
        if (block.kind === "h") return <h3 key={key}>{block.text}</h3>;
        if (block.kind === "p") return <p key={key}><Runs runs={block.runs} /></p>;
        if (block.kind === "table") {
          const width = Math.max(...block.rows.map((r) => r.length));
          const pad = (row) => [...row, ...Array(width - row.length).fill([])];
          return (
            <div key={key} className="table-wrap">
              <table className="rich-table">
                <thead><tr>{pad(block.rows[0]).map((cell, j) => <th key={j}><Runs runs={cell} /></th>)}</tr></thead>
                <tbody>{block.rows.slice(1).map((row, r) => (
                  <tr key={r}>{pad(row).map((cell, j) => <td key={j}><Runs runs={cell} /></td>)}</tr>
                ))}</tbody>
              </table>
            </div>
          );
        }
        const List = block.kind === "ol" ? "ol" : "ul";
        return <List key={key}>{block.runs.map((runs, i) => <li key={`${i}-${block.items[i]}`}><Runs runs={runs} /></li>)}</List>;
      })}
    </div>
  );
}

function Guide({ guide, open, onToggle }) {
  return (
    <article className="panel look">
      <button type="button" className="line-btn" aria-expanded={open} onClick={onToggle}>
        <Icon name={open ? "down" : "right"} size={18} />
        <span className="grow min0">
          <span className="line-name">{guide.title}</span>
          {guide.tags.length ? <span className="line-sub">{guide.tags.join(" · ")}</span> : null}
        </span>
      </button>
      {open ? <GuideText markdown={guide.body_md} /> : null}
    </article>
  );
}

function Service({ service }) {
  const facts = [SERVICE_KINDS[service.kind], SERVICE_STATUSES[service.status], service.address,
    service.valid_until ? `до ${day(service.valid_until)}` : ""].filter(Boolean);
  return (
    <div className="service">
      <div className="line-name">{service.name}</div>
      {facts.length ? <div className="meta">{facts.join(" · ")}</div> : null}
      {service.price_note ? <div className="line-sub prewrap">{service.price_note}</div> : null}
      {service.notes ? <div className="line-sub prewrap">{service.notes}</div> : null}
      {service.url && isHttpUrl(service.url)
        ? <a className="more" href={service.url} target="_blank" rel="noopener noreferrer"><Icon name="external" size={16} /> открыть</a> : null}
    </div>
  );
}

/** Guides by category and the masters, salons and ateliers she found. */
export default function Guides() {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(null);
  useEffect(() => {
    let alive = true;
    Promise.all([api("/guides"), api("/services")])
      .then(([guides, services]) => { if (alive) setData({ guides: guides.guides, services: services.services }); })
      .catch((err) => { if (alive) setError(err.message); });
    return () => { alive = false; };
  }, []);

  let content;
  if (error) content = <ErrorNote>{error}</ErrorNote>;
  else if (!data) content = <p className="muted" role="status">Загружаю…</p>;
  else if (!data.guides.length && !data.services.length) {
    content = (
      <Empty title="Гайдов пока нет">
        Здесь будут гайды по стилю и уходу, мастера и салоны.
      </Empty>
    );
  } else {
    content = (
      <>
        {guideGroups(data.guides).map((group) => (
          <section className="routine-group" key={group.name}>
            <SectionTitle aside={<span className="meta">{group.guides.length} {plural(group.guides.length, "гайд", "гайда", "гайдов")}</span>}>
              {group.name}
            </SectionTitle>
            <div className="look-list">
              {group.guides.map((guide) => (
                <Guide key={guide.id} guide={guide} open={open === guide.id} onToggle={() => setOpen(open === guide.id ? null : guide.id)} />
              ))}
            </div>
          </section>
        ))}
        {data.services.length ? (
          <section className="panel" aria-label="Мастера и места">
            <SectionTitle>Мастера и места</SectionTitle>
            {data.services.map((service) => <Service key={service.id} service={service} />)}
          </section>
        ) : null}
      </>
    );
  }
  return (
    <>
      <PageTitle>Гайды</PageTitle>
      <SubNav label="Я" pages={pagesOf("me")} current="guides" />
      {content}
    </>
  );
}
