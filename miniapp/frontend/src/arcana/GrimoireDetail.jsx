// Arcana: a grimoire entry.
import { useApi } from "../hooks/useApi";
import { adaptGrimoireDetail } from "../adapters";
import { FONT_MONO, H, T, fs } from "../theme.js";
import { Empty, ErrorBox } from "../ui/primitives.jsx";
import { GRIM_GOLD, GRIM_SAGE, GrimoireThemeChip } from "./Grimoire.jsx";

export function GrimoireDetail({ s, id }) {
  const { data, loading, error, refetch } = useApi(id ? `/api/arcana/grimoire/${id}` : null, [id]);
  if (loading) return <Empty s={s} text="Загружаю..." />;
  if (error) return <ErrorBox s={s} error={error} refetch={refetch} />;
  const g = adaptGrimoireDetail(data);
  if (!g) return null;
  const catIcon = g.cat ? g.cat.split(" ")[0] : "📖";
  const catLabel = g.cat ? g.cat.split(" ").slice(1).join(" ") || g.cat : "";
  return (
    <div>
      {/* Шапка: иконка + caption uppercase золотым + название Lora */}
      <div style={{ display: "flex", gap: 12, alignItems: "flex-start", marginBottom: 10 }}>
        <div style={{ fontSize: fs(28), lineHeight: 1, marginTop: 2 }}>{catIcon}</div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{
            fontFamily: FONT_MONO, fontSize: fs(10), color: GRIM_GOLD,
            letterSpacing: "0.3em", textTransform: "uppercase", marginBottom: 4,
          }}>
            {catLabel || "запись"}
          </div>
          <div style={{ ...T.h1, color: s.text }}>
            {g.name}
          </div>
          {g.themes.length > 0 && (
            <div style={{ display: "flex", gap: 4, flexWrap: "wrap", marginTop: 8 }}>
              {g.themes.map((t, i) => <GrimoireThemeChip key={i} theme={t} />)}
            </div>
          )}
        </div>
      </div>

      {/* Текст — Lora 14, накладной border-left золотом */}
      <div style={{
        padding: "14px 16px", marginBottom: 12,
        background: s.card, borderRadius: 12,
        borderLeft: `2px solid ${GRIM_GOLD}`,
        backdropFilter: "blur(10px)",
      }}>
        <div style={{
          fontFamily: FONT_MONO, fontSize: fs(9), color: s.tM,
          letterSpacing: "0.25em", textTransform: "uppercase", marginBottom: 6,
        }}>Текст</div>
        <div style={{
          fontFamily: H, fontSize: fs(14), color: s.text,
          lineHeight: 1.7, whiteSpace: "pre-wrap",
        }}>
          {g.content || "Текст пока не заполнен."}
        </div>
      </div>

      {/* Источник + бэйдж «Проверено» */}
      {(g.source || g.verified) && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          {g.source && (
            <div style={{
              flex: 1, minWidth: 120,
              padding: "10px 12px", borderRadius: 10,
              background: s.card, border: `1px solid ${s.brd}`,
              fontSize: fs(11), color: s.tS,
            }}>
              <div style={{
                fontFamily: FONT_MONO, fontSize: fs(9), color: s.tM,
                letterSpacing: "0.25em", textTransform: "uppercase", marginBottom: 4,
              }}>Источник</div>
              <div style={{ color: s.text }}>📚 {g.source}</div>
            </div>
          )}
          {g.verified && (
            <div style={{
              padding: "10px 12px", borderRadius: 10,
              background: `${GRIM_SAGE}1f`, border: `1px solid ${GRIM_SAGE}55`,
              fontSize: fs(12), color: GRIM_SAGE, fontWeight: 500,
              display: "flex", alignItems: "center", gap: 6,
            }}>
              ✓ Проверено
            </div>
          )}
        </div>
      )}
    </div>
  );
}
