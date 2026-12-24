// Arcana: grimoire tab, client avatar, barter and object photos.
import { useState } from "react";
import { createPortal } from "react-dom";
import { useApi } from "../hooks/useApi";
import { adaptGrimoire } from "../adapters";
import { Trash2 } from "lucide-react";
import { H, T, fs } from "../theme.js";
import { Empty, ErrorBox, Glass, Pill, SectionLabel } from "../ui/primitives.jsx";
import { SubmitBtn } from "../ui/forms.jsx";
import { SearchInput } from "../ui/lists.jsx";
import { notify } from "../data/notice.js";

// ═══════════════════════════════════════════════════════════════
// ARCANA — GRIMOIRE
// ═══════════════════════════════════════════════════════════════

export const GRIM_GOLD = "#d4a843";

const GRIM_GOLD_BG = "rgba(212,168,67,0.10)";

export const GRIM_SAGE = "#5a9a8a";

// «2 окт · 25 лет» из ISO YYYY-MM-DD
const RU_MONTH_SHORT_LOCAL = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];

export function formatBirthday(iso) {
  if (!iso) return "";
  const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!m) return iso;
  const y = +m[1], mo = +m[2], d = +m[3];
  const today = new Date();
  let age = today.getFullYear() - y;
  const beforeBday = today.getMonth() + 1 < mo || (today.getMonth() + 1 === mo && today.getDate() < d);
  if (beforeBday) age -= 1;
  const ageWord = age === 1 ? "год" : (age >= 2 && age <= 4) ? "года" : "лет";
  return `${d} ${RU_MONTH_SHORT_LOCAL[mo - 1]}${age > 0 ? ` · ${age} ${ageWord}` : ""}`;
}

// Avatar клиента — фото из Cloudinary, fallback на инициал.
export function ClientAvatar({ s, photoUrl, initial, size = 36, radius = "50%", textColor }) {
  const [broken, setBroken] = useState(false);
  if (photoUrl && !broken) {
    return (
      <img
        src={photoUrl}
        alt={initial || "?"}
        onError={() => setBroken(true)}
        style={{
          width: size, height: size, borderRadius: radius,
          objectFit: "cover", flexShrink: 0,
          background: `${s.acc}22`,
        }}
      />
    );
  }
  return (
    <div
      style={{
        width: size, height: size, borderRadius: radius,
        background: `${s.acc}22`,
        display: "flex", alignItems: "center", justifyContent: "center",
        fontSize: fs(size >= 60 ? 28 : 14),
        color: textColor || s.acc, fontWeight: 500, fontFamily: H,
        flexShrink: 0,
      }}
    >
      {initial || "?"}
    </div>
  );
}

// Галерея фото-объектов с inline-просмотром, edit заметки и delete.
export function ClientBarter({ s, clientName }) {
  const { data, refetch } = useApi('/api/arcana/barter?only_open=true');
  const groups = data?.by_group || [];
  // Эвристика: показываем группы, где имя клиента встречается в Группа (например
  // «Расклад на работу — Нюша», «Ритуал очищения · Нюша»).
  const matched = groups.filter((g) =>
    clientName && (g.group || "").toLowerCase().includes((clientName || "").toLowerCase())
  );
  if (matched.length === 0) return null;

  const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";
  const toggle = async (id) => {
    try {
      await fetch(`/api/lists/${id}/done`, {
        method: "POST",
        headers: { "X-Telegram-Init-Data": initData },
      });
      refetch?.();
    } catch (_) {}
  };

  return (
    <>
      <SectionLabel s={s}>🔄 Бартер</SectionLabel>
      {matched.map((g, i) => (
        <Glass key={i} s={s} style={{ padding: "10px 14px", marginBottom: 6 }}>
          <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 4 }}>{g.group}</div>
          {g.items.map((it) => (
            <div
              key={it.id}
              onClick={() => !it.done && toggle(it.id)}
              style={{
                display: "flex", alignItems: "center", gap: 10,
                padding: "4px 0",
                opacity: it.done ? 0.5 : 1, cursor: it.done ? "default" : "pointer",
                fontSize: fs(13),
              }}
            >
              <span>{it.done ? "☑️" : "◻️"}</span>
              <span style={{ textDecoration: it.done ? "line-through" : "none", color: s.text }}>
                {it.name}
              </span>
            </div>
          ))}
        </Glass>
      ))}
    </>
  );
}

export function ObjectPhotosGallery({ s, clientId, photos, onChanged }) {
  const [openIdx, setOpenIdx] = useState(null);
  return (
    <>
      <SectionLabel s={s}>📷 Фото для гадания</SectionLabel>
      <div style={{ display: "flex", gap: 8, overflowX: "auto", paddingBottom: 6, marginBottom: 12 }}>
        {photos.map((p, i) => (
          <div
            key={i}
            onClick={() => setOpenIdx(i)}
            style={{
              flexShrink: 0, position: "relative",
              width: 60, height: 60, cursor: "pointer",
            }}
          >
            <img
              src={p.url}
              alt={`object-${i}`}
              style={{
                width: 60, height: 60, borderRadius: 8,
                objectFit: "cover",
                border: `1px solid ${s.brd}`,
                display: "block",
              }}
            />
            {p.note && (
              <span style={{
                position: "absolute", bottom: 2, right: 2,
                fontSize: 10, lineHeight: 1, padding: "2px 3px",
                background: "rgba(0,0,0,0.55)", borderRadius: 6,
                color: "#fff",
              }}>📝</span>
            )}
          </div>
        ))}
      </div>
      {openIdx !== null && photos[openIdx] && (
        <ObjectPhotoSheet
          s={s}
          clientId={clientId}
          index={openIdx}
          photo={photos[openIdx]}
          onClose={() => setOpenIdx(null)}
          onChanged={() => { setOpenIdx(null); onChanged?.(); }}
        />
      )}
    </>
  );
}

function ObjectPhotoSheet({ s, clientId, index, photo, onClose, onChanged }) {
  const [note, setNote] = useState(photo.note || "");
  const [busy, setBusy] = useState(null);
  const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";

  const save = async () => {
    setBusy("save");
    try {
      const r = await fetch(`/api/arcana/clients/${clientId}/object_photo/${index}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Init-Data": initData,
        },
        body: JSON.stringify({ note }),
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status);
      onChanged?.();
    } catch (e) {
      notify("Не получилось: " + e.message);
    } finally { setBusy(null); }
  };

  const remove = async () => {
    if (!confirm("Удалить фото?")) return;
    setBusy("delete");
    try {
      const r = await fetch(`/api/arcana/clients/${clientId}/object_photo/${index}`, {
        method: "DELETE",
        headers: { "X-Telegram-Init-Data": initData },
      });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status);
      onChanged?.();
    } catch (e) {
      notify("Не получилось: " + e.message);
    } finally { setBusy(null); }
  };

  return createPortal((
    <>
      <div className="acc-sheet-overlay" onClick={onClose} />
      <div className="acc-sheet" onClick={(e) => e.stopPropagation()}>
        <div className="acc-grip" />
        <Glass s={s} style={{ padding: 4, marginBottom: 12 }}>
          <img
            src={photo.url}
            alt="object"
            style={{ width: "100%", borderRadius: 8, display: "block" }}
          />
        </Glass>
        <div style={{ fontSize: fs(11), color: s.tS, marginBottom: 6 }}>Заметка</div>
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Добавить заметку…"
          rows={3}
          style={{
            width: "100%", padding: "10px 12px", borderRadius: 10,
            border: `1px solid ${s.brd}`, background: s.card, color: s.text,
            fontSize: fs(13), fontFamily: "inherit", resize: "vertical",
            marginBottom: 10,
          }}
        />
        <div style={{ display: "flex", gap: 8 }}>
          <div style={{ flex: 1 }}>
            <SubmitBtn
              s={s}
              disabled={!!busy}
              label={busy === "save" ? "Сохраняю..." : "Сохранить"}
              onClick={save}
            />
          </div>
          <div
            onClick={busy ? undefined : remove}
            style={{
              padding: "12px 14px", borderRadius: 12,
              background: `${s.red}1f`, border: `1px solid ${s.red}55`,
              color: s.red, cursor: busy ? "not-allowed" : "pointer",
              fontSize: fs(14), fontWeight: 500, display: "flex", alignItems: "center",
              marginTop: 12, opacity: busy ? 0.6 : 1,
            }}
          >
            <Trash2 size={fs(15)} />
          </div>
        </div>
      </div>
    </>
  ), document.body);
}

export function GrimoireThemeChip({ theme }) {
  return (
    <span style={{
      fontSize: 10, padding: "2px 7px", borderRadius: 8,
      color: GRIM_GOLD, background: GRIM_GOLD_BG,
      whiteSpace: "nowrap",
    }}>{theme}</span>
  );
}

export function ArGrimoire({ s, openGrimoire }) {
  const [cat, setCat] = useState("all");
  const [q, setQ] = useState("");
  const params = [];
  if (cat !== "all") params.push(`cat=${encodeURIComponent(cat)}`);
  if (q) params.push(`q=${encodeURIComponent(q)}`);
  const path = "/api/arcana/grimoire" + (params.length ? "?" + params.join("&") : "");
  const { data, loading, error, refetch } = useApi(path, [cat, q]);
  const view = loading || error ? { items: [], categories: [] } : adaptGrimoire(data);
  const totalAll = view.categories.reduce((a, c) => a + (c.count || 0), 0);
  const cats = [{ name: "all", count: totalAll }, ...view.categories];

  // Префикс: иконка категории — первое emoji-слово (📿 / 🧴 / ✨ / 📝)
  const catIcon = (name) => {
    if (!name || name === "all") return null;
    const first = name.split(" ")[0];
    return first;
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div className="page-title">Гримуар</div>
      <SearchInput s={s} value={q} onChange={setQ} placeholder="Поиск в гримуаре" />
      <div className="tabrow" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {cats.map((c) => (
          <Pill key={c.name} s={s} active={cat === c.name} onClick={() => setCat(c.name)}>
            {c.name === "all" ? "Все" : c.name} · {c.count}
          </Pill>
        ))}
      </div>
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && view.items.length === 0 && (
        <Empty
          s={s}
          emoji="📖"
          title={cat === "all" ? "Гримуар пуст" : "В этой категории пусто"}
          text={
            cat === "all"
              ? 'Добавляй через бота: «запиши в гримуар: …»'
              : 'В этой категории пока ничего. Добавь через бота: «запиши в гримуар: …»'
          }
        />
      )}
      {!loading && !error && view.items.map((g) => (
        <Glass
          key={g.id}
          s={s}
          style={{ padding: "12px 14px", marginBottom: 6 }}
          onClick={openGrimoire ? () => openGrimoire({ id: g.id }) : undefined}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            {catIcon(g.cat) && (
              <span style={{ fontSize: fs(15), flexShrink: 0 }}>{catIcon(g.cat)}</span>
            )}
            <span style={{
              ...T.h2, color: s.text, flex: 1, minWidth: 0,
              overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
            }}>
              {g.name || "—"}
            </span>
            {g.verified && (
              <span style={{ color: GRIM_SAGE, fontSize: fs(13), flexShrink: 0 }}>✓</span>
            )}
          </div>
          {g.themes.length > 0 && (
            <div style={{ display: "flex", gap: 4, flexWrap: "wrap", marginTop: 6 }}>
              {g.themes.map((t, i) => <GrimoireThemeChip key={i} theme={t} />)}
            </div>
          )}
          {g.preview && (
            <div style={{ fontSize: fs(12), color: s.tS, marginTop: 6, lineHeight: 1.5 }}>
              {g.preview}
            </div>
          )}
          {g.source && (
            <div style={{ fontSize: fs(10), color: s.tM, marginTop: 6 }}>
              📚 {g.source}
            </div>
          )}
        </Glass>
      ))}
    </div>
  );
}
