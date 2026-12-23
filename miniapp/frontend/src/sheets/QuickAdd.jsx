// The «+» menu.
import { Brain, Camera, Check, List as ListIcon, StickyNote, Users, Wallet } from "lucide-react";
import { BookOpen, Sparkles } from "../ui/icons.jsx";
import { B, fs } from "../theme.js";

// ═══════════════════════════════════════════════════════════════
// QUICK ADD — grid 2-col с иконками
// Nexus и Arcana — разные наборы
// ═══════════════════════════════════════════════════════════════

export const NEXUS_ADD = [
  { key: "expense", icon: Wallet, label: "Финансы" },
  { key: "task", icon: Check, label: "Задача" },
  { key: "note", icon: StickyNote, label: "Заметка" },
  { key: "list", icon: ListIcon, label: "В список" },
  { key: "memory", icon: Brain, label: "В память" },
];

export const ARCANA_ADD = [
  { key: "work", icon: Sparkles, label: "Работа" },
  { key: "grimoire", icon: BookOpen, label: "В гримуар" },
  { key: "client", icon: Users, label: "Клиент" },
  { key: "expense", icon: Wallet, label: "Финансы" },
  { key: "photo", icon: Camera, label: "Фото расклада" },
  { key: "ritual_photo", icon: Camera, label: "Фото ритуала" },
];

export function QuickAdd({ s, actions, onPick }) {
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "1fr 1fr",
        gap: 8,
      }}
    >
      {actions.map((a) => {
        const Ic = a.icon;
        return (
          <div
            key={a.key}
            onClick={() => onPick(a.key)}
            style={{
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              gap: 8,
              padding: "18px 10px",
              background: s.card,
              border: `1px solid ${s.brd}`,
              borderRadius: 14,
              backdropFilter: "blur(10px)",
              cursor: "pointer",
              minHeight: 80,
              transition: "all 0.15s",
            }}
          >
            <div
              style={{
                width: 38,
                height: 38,
                borderRadius: 19,
                background: `${s.acc}18`,
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <Ic size={fs(20)} color={s.acc} />
            </div>
            <span style={{ fontSize: fs(12), color: s.text, fontFamily: B }}>{a.label}</span>
          </div>
        );
      })}
    </div>
  );
}
