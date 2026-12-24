// A task row shared by Nexus and Arcana screens.
import { catName } from '../shell/logic.js'
import { Icon } from '../shell/Brain.jsx'
import { Bell } from "lucide-react";
import { fs } from "../theme.js";
import { Chk, Glass, PrioDot } from "./primitives.jsx";

// ═══════════════════════════════════════════════════════════════
// TASK LIST ITEM (общий компонент)
// ═══════════════════════════════════════════════════════════════

const TaskRow = ({ s, t, done, onToggle, onOpen, withTime }) => (
  <Glass
    s={s}
    style={{
      padding: "10px 14px",
      marginBottom: 6,
      opacity: done ? 0.45 : 1,
      display: "flex",
      gap: 10,
      alignItems: "center",
    }}
  >
    {withTime && t.time && (
      <span
        style={{
          fontFamily: "'SF Mono', Menlo, monospace",
          fontSize: fs(14),
          color: s.acc,
          fontWeight: 600,
          minWidth: 44,
        }}
      >
        {t.time}
        {t.timeOrigin && <span style={{ fontWeight: 400, fontSize: fs(11), opacity: 0.7 }}> ({t.timeOrigin})</span>}
      </span>
    )}
    <Chk s={s} done={done} onClick={onToggle} />
    <div style={{ flex: 1, minWidth: 0 }} onClick={onOpen}>
      <div
        style={{
          display: "flex", alignItems: "center", gap: 6,
          textDecoration: done ? "line-through" : "none",
        }}
      >
        {/* wave8.33: категория — после заголовка, как отдельная сущность
            справа. Один стиль бейджа на обеих вкладках (день + задачи). */}
        <span style={{
          flex: 1, minWidth: 0,
          fontSize: fs(16),
          color: s.text,
          fontWeight: 500,
          wordBreak: "break-word",
        }}>
          {t.title}
        </span>
        {t.cat && (
          <span style={{
            display: "inline-flex", alignItems: "center",
            padding: "3px 9px", borderRadius: 10,
            fontSize: fs(13), background: `${s.acc}33`, color: s.text, fontWeight: 500,
            flexShrink: 0, whiteSpace: "nowrap",
          }}>
            {catName(t.cat)}
          </span>
        )}
      </div>
      <div
        style={{
          fontSize: fs(13),
          color: s.text,
          opacity: 0.72,
          marginTop: 3,
          display: "flex",
          gap: 8,
          alignItems: "center",
        }}
      >
        {/* #58: gap: 6 + раздельные children — между эмодзи и текстом
            видимый отступ, иначе 📅 слипается с цифрой даты. */}
        {t.deadlineTime && (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Icon name="cal" /><span>{t.deadlineTime}</span>
          </span>
        )}
        {(t.reminderTime || t.reminderDate) && (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Bell size={fs(12)} /><span>{[t.reminderDate, t.reminderTime].filter(Boolean).join(" ")}</span>
          </span>
        )}
        {t.rem && !t.reminderTime && (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <Bell size={fs(12)} /><span>{t.rem}</span>
          </span>
        )}
        {t.rpt && <span>{t.rpt}</span>}
        {t.date && !t.deadlineTime && <span>{t.date}</span>}
        {t.streak > 0 && <span><Icon name="fire" /> {t.streak}</span>}
      </div>
    </div>
    <PrioDot s={s} prio={t.prio} />
  </Glass>
);
