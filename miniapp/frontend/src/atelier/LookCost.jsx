import React, { useEffect, useState } from "react";
import { api } from "./api.js";
import { sumText } from "./logic.js";

/** What the things of a look cost: paid prices, then the cheapest shop links for the rest, and how many have no price. */
export default function LookCost({ ids }) {
  const [cost, setCost] = useState(null);
  const key = ids.join(",");
  useEffect(() => {
    if (!ids.length) { setCost(null); return undefined; }
    let alive = true;
    const query = new URLSearchParams(ids.map((id) => ["ids", String(id)])).toString();
    api(`/look-cost?${query}`).then((c) => { if (alive) setCost(c); }).catch(() => { if (alive) setCost(null); });
    return () => { alive = false; };
  }, [key]);                                                         // eslint-disable-line react-hooks/exhaustive-deps
  if (!cost) return null;
  const paid = cost.total || Object.keys(cost.total_other || {}).length
    ? sumText({ cost: cost.total, approx: cost.total_approx, cost_other: cost.total_other }) : "";
  const links = cost.from_links || Object.keys(cost.from_links_other || {}).length
    ? sumText({ cost: cost.from_links, approx: cost.from_links_approx, cost_other: cost.from_links_other }) : "";
  return (
    <div className="look-cost">
      <span className="label">стоимость образа</span>
      <span className="mono">{paid || (links ? "" : "цен нет")}{links ? `${paid ? " + " : ""}${links} по ссылкам` : ""}</span>
      {cost.unpriced.length ? <span className="meta">без цены: {cost.unpriced.length}</span> : null}
    </div>
  );
}
