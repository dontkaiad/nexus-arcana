// Arcana: the client screen.
import { useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptClientDossier } from "../adapters";
import { SelfDetailHeader } from "../components/self/SelfClientCard.jsx";
import ErrorBoundary from "../components/ErrorBoundary.jsx";
import { FromPeopleBlock, LinkBar } from "../people/ClientLink.jsx";
import { StickyNote } from "lucide-react";
import { H, T, fs } from "../theme.js";
import { Empty, ErrorBox, Glass, Metric, Pill, SectionLabel, Sheet } from "../ui/primitives.jsx";
import { ClientAvatar, ClientBarter, ObjectPhotosGallery, formatBirthday } from "./Grimoire.jsx";
import { ClientEditForm } from "./forms.jsx";

// ═══════════════════════════════════════════════════════════════
// CLIENT DETAIL SHEET (из v2)
// ═══════════════════════════════════════════════════════════════

export function ClientDetail({ s, id, onOpenPerson }) {
  const { data, loading, error, refetch } = useApi(id ? `/api/arcana/clients/${id}` : null, [id]);
  const [editOpen, setEditOpen] = useState(false);
  const [wSeg, setWSeg] = useState("active");  // #154 C4: таб Работ клиента
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const c = adaptClientDossier(data);
  if (!c) return null;
  const isSelf = c.self;
  const contactItems = (c.contact || "")
    .split(/[,;\n]+/)
    .map((x) => x.trim())
    .filter(Boolean)
    .map((raw) => {
      const isHandle = raw.startsWith("@");
      return { raw, icon: isHandle ? "✈️" : "📱" };
    });
  return (
    <div>
      {isSelf ? (
        <div style={{ position: "relative" }}>
          <SelfDetailHeader client={c} />
          <span
            onClick={() => setEditOpen((v) => !v)}
            style={{
              position: "absolute", top: 14, right: 14,
              cursor: "pointer", color: "rgba(220,230,220,0.55)",
              display: "flex", zIndex: 5,
            }}
            title="Редактировать"
          >
            <StickyNote size={fs(15)} />
          </span>
        </div>
      ) : (
      <div
        style={{
          display: "flex", gap: 14, marginBottom: 16,
        }}
      >
        {c.photo_url ? (
          <ClientAvatar s={s} photoUrl={c.photo_url} initial={c.initial} size={64} radius={16} />
        ) : (
          <div
            style={{
              width: 64,
              height: 64,
              borderRadius: 16,
              background: `linear-gradient(135deg, ${s.acc}, ${s.acc}aa)`,
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: fs(28),
              color: "#fff",
              fontFamily: H,
              fontWeight: 500,
              flexShrink: 0,
            }}
          >
            {c.initial}
          </div>
        )}
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ ...T.h1, display: "flex", alignItems: "center", gap: 6 }}>
            <span>{(c.status || "").split(" ")[0]} {c.name}</span>
            <span
              onClick={() => setEditOpen((v) => !v)}
              style={{ marginLeft: "auto", cursor: "pointer", color: s.tS, display: "flex" }}
              title="Редактировать"
            >
              <StickyNote size={fs(15)} />
            </span>
          </div>
          {contactItems.length > 0 ? (
            <div style={{ fontSize: fs(12), color: s.tS, marginTop: 3, display: "flex", flexDirection: "column", gap: 2 }}>
              {contactItems.map((it, i) => (
                <span key={i}>{it.icon} {it.raw}</span>
              ))}
              <span style={{ opacity: 0.7 }}>с {c.since}</span>
            </div>
          ) : (
            <div style={{ fontSize: fs(12), color: s.tS, marginTop: 3 }}>с {c.since}</div>
          )}
          <div style={{ fontSize: fs(12), color: s.text, marginTop: 5 }}>
            <span style={{ color: s.tS }}>Запрос:</span> {c.request || "—"}
          </div>
          {c.birthday && (
            <div style={{ fontSize: fs(12), color: s.text, marginTop: 5 }}>
              🎂 {formatBirthday(c.birthday)}
            </div>
          )}
        </div>
      </div>
      )}

      <LinkBar s={s} Sheet={Sheet} client={c} onChanged={refetch} onOpenPerson={onOpenPerson} />

      {editOpen && (
        <ErrorBoundary label="client-edit" inline onBack={() => setEditOpen(false)}>
          <ClientEditForm
            s={s}
            client={c}
            isSelf={isSelf}
            onSaved={() => { setEditOpen(false); refetch(); }}
          />
        </ErrorBoundary>
      )}

      {isSelf ? (
        <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: 6, marginBottom: 12 }}>
          <Metric s={s} v={c.sessions} sub="сеансов" />
        </div>
      ) : (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 6, marginBottom: 12 }}>
          <Metric s={s} v={`${(c.total / 1000).toFixed(1)}к`} unit="₽" sub="всего" accent={s.acc} />
          <Metric
            s={s}
            v={`${(c.debt / 1000).toFixed(1)}к`}
            unit="₽"
            sub="долг"
            accent={c.debt > 0 ? s.red : s.acc}
          />
          <Metric s={s} v={c.sessions} sub="сеансов" />
        </div>
      )}

      <Glass s={s} accent={s.acc} style={{ marginBottom: 14 }}>
        <div style={{ fontSize: fs(10), color: s.tS, marginBottom: 4, display: "inline-flex", alignItems: "center", gap: 4 }}>
          <StickyNote size={fs(11)} /> Заметки
        </div>
        <div style={{ fontSize: fs(13), color: s.text, lineHeight: 1.55, whiteSpace: "pre-line" }}>{c.notes || "—"}</div>
      </Glass>

      <FromPeopleBlock s={s} Sheet={Sheet} client={c} onChanged={refetch} />

      {c.photos.length > 0 && (
        <ObjectPhotosGallery
          s={s}
          clientId={c.id}
          photos={c.photos}
          onChanged={refetch}
        />
      )}

      <ClientBarter s={s} clientName={c.name} />

      {c.works.length > 0 && (() => {
        const active = c.works.filter((w) => !w.done);
        const doneW = c.works.filter((w) => w.done);
        const shown = wSeg === "done" ? doneW : active;
        return (
          <>
            <SectionLabel s={s} meta={`${active.length} активных`}>🔮 Работы</SectionLabel>
            <div style={{ display: "flex", gap: 6, marginBottom: 8 }}>
              <Pill s={s} active={wSeg === "active"} onClick={() => setWSeg("active")}>
                Активные{active.length ? ` · ${active.length}` : ""}
              </Pill>
              {doneW.length > 0 && (
                <Pill s={s} active={wSeg === "done"} onClick={() => setWSeg("done")}>
                  Завершённые · {doneW.length}
                </Pill>
              )}
            </div>
            {shown.length === 0 && (
              <div style={{ fontSize: fs(12), color: s.tM, padding: "4px 2px 10px" }}>
                {wSeg === "done" ? "Нет завершённых" : "Нет активных работ"}
              </div>
            )}
            {shown.map((w) => (
              <div key={w.id} style={{
                display: "flex", gap: 8, alignItems: "center",
                padding: "8px 2px", borderBottom: `1px solid ${s.brd}`,
                fontSize: fs(12), opacity: w.done ? 0.6 : 1,
              }}>
                <span>{w.done ? "✅" : (w.category ? String(w.category).split(" ")[0] : "🔮")}</span>
                <span style={{
                  color: s.text, flex: 1,
                  textDecoration: w.done ? "line-through" : "none",
                }}>{w.title}</span>
                {w.deadline && <span style={{ color: s.tM }}>{w.deadline}</span>}
              </div>
            ))}
          </>
        );
      })()}

      <SectionLabel s={s}>История</SectionLabel>
      {c.history.map((h, i) => (
        <div
          key={i}
          style={{
            display: "flex",
            gap: 10,
            padding: "8px 2px",
            alignItems: "center",
            borderBottom: `1px solid ${s.brd}`,
            fontSize: fs(12),
          }}
        >
          <span style={{ color: s.tM, minWidth: 50 }}>{h.date}</span>
          <span style={{ fontSize: fs(14) }}>{h.type}</span>
          <span style={{ color: s.text, flex: 1 }}>{h.desc}</span>
          {h.amount > 0 && (
            <span style={{ color: s.acc, fontWeight: 500 }}>
              {h.amount.toLocaleString()} ₽
            </span>
          )}
          <span>{h.paid ? "✅" : "⏳"}</span>
        </div>
      ))}
    </div>
  );
}
