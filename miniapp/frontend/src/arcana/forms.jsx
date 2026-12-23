// Arcana: quick-add forms (work, grimoire, session photo, client).
import { ErrorBox } from '../ui/primitives.jsx'
import { useEffect, useMemo, useRef, useState } from "react";
import { useApi } from "../hooks/useApi";
import { adaptRituals, adaptSessions } from "../adapters";
import { apiGet, apiPost } from "../api";
import { B, fs } from "../theme.js";
import { Empty, Glass, Pill, PillSelect } from "../ui/primitives.jsx";
import { Input, PRIOS, Select, SubmitBtn } from "../ui/forms.jsx";
import { SearchInput } from "../ui/lists.jsx";
import { notify } from "../data/notice.js";

// #203: создание 🔮 Работы из Mini App (структурная форма, без Haiku).
export function WorkForm({ s, onSubmit, busy }) {
  const [title, setTitle] = useState("");
  const [cat, setCat] = useState("");
  const [prio, setPrio] = useState("⚪");
  const [date, setDate] = useState("");
  const [time, setTime] = useState("");
  const [wantsReminder, setWantsReminder] = useState(false);
  const [remTime, setRemTime] = useState("09:00");
  const [clientId, setClientId] = useState("");
  const [duration, setDuration] = useState("");   // минуты; пусто — не задана (как у задач)
  const [cats, setCats] = useState([]);
  const [clients, setClients] = useState([]);

  useEffect(() => {
    let off = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=work");
        if (!off && r?.categories) setCats(r.categories);
      } catch (_) { /* ignore */ }
      try {
        const c = await apiGet("/api/arcana/clients");
        if (!off && c?.clients) setClients(c.clients.map((x) => ({ id: String(x.id), name: x.name })));
      } catch (_) { /* ignore */ }
    })();
    return () => { off = true; };
  }, []);

  const valid = title.trim().length > 0;
  const clientNames = clients.map((c) => c.name);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Input s={s} value={title} onChange={setTitle} placeholder="Что за работа" />
      <div style={{ fontSize: fs(11), color: s.tS }}>Категория</div>
      {cats.length > 0
        ? <PillSelect s={s} value={cat} onChange={setCat} options={cats} />
        : <Input s={s} value={cat} onChange={setCat} placeholder="🃏 Расклад" />}
      <div style={{ fontSize: fs(11), color: s.tS }}>Приоритет</div>
      <PillSelect s={s} value={prio} onChange={setPrio} options={PRIOS} />
      {clientNames.length > 0 && (
        <>
          <div style={{ fontSize: fs(11), color: s.tS }}>Клиент (опционально)</div>
          <PillSelect
            s={s}
            value={clients.find((c) => c.id === clientId)?.name || ""}
            onChange={(nm) => {
              const c = clients.find((x) => x.name === nm);
              setClientId(c && c.id === clientId ? "" : (c ? c.id : ""));
            }}
            options={clientNames}
          />
        </>
      )}
      <div style={{ fontSize: fs(11), color: s.tS }}>📅 Дедлайн (опционально)</div>
      <div style={{ display: "flex", gap: 8 }}>
        <div style={{ flex: 1 }}><Input s={s} value={date} onChange={setDate} placeholder="Дата" type="date" /></div>
        <div style={{ flex: 1 }}><Input s={s} value={time} onChange={setTime} placeholder="чч:мм" type="time" /></div>
      </div>
      <div style={{ fontSize: fs(11), color: s.tS }}>⏱ Длительность (мин)</div>
      <Input s={s} value={duration} onChange={setDuration} placeholder="пусто — не задана" type="number" min="1" inputMode="numeric" />
      <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: fs(12), color: s.text, cursor: "pointer" }}>
        <input type="checkbox" checked={wantsReminder} onChange={(e) => setWantsReminder(e.target.checked)} />
        🔔 Напоминание
      </label>
      {wantsReminder && (
        <div style={{ display: "flex", gap: 8 }}>
          <div style={{ flex: 1 }}><Input s={s} value={date} onChange={setDate} placeholder="Дата" type="date" /></div>
          <div style={{ flex: 1 }}><Input s={s} value={remTime} onChange={setRemTime} placeholder="чч:мм" type="time" /></div>
        </div>
      )}
      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : "Создать работу"}
        onClick={onSubmit(async () => {
          await apiPost("/api/arcana/works", {
            title: title.trim(),
            category: cat || null,
            prio,
            date: date || null,
            deadline_time: date && time ? time : null,
            reminder_date: wantsReminder ? (date || null) : null,
            reminder_time: wantsReminder ? (remTime || "09:00") : null,
            client_id: clientId || null,
            duration_min: duration ? parseInt(duration, 10) : null,
          });
        })}
      />
    </div>
  );
}

// #203: создание записи 📖 Гримуара из Mini App.
export function GrimoireForm({ s, onSubmit, busy }) {
  const [title, setTitle] = useState("");
  const [cat, setCat] = useState("📝 Заметка");
  const [themes, setThemes] = useState("");
  const [text, setText] = useState("");
  const [source, setSource] = useState("");
  const [cats, setCats] = useState([]);

  useEffect(() => {
    let off = false;
    (async () => {
      try {
        const r = await apiGet("/api/categories?type=grimoire");
        if (!off && r?.categories?.length) { setCats(r.categories); setCat(r.categories[0]); }
      } catch (_) { /* ignore */ }
    })();
    return () => { off = true; };
  }, []);

  const valid = title.trim().length > 0;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Input s={s} value={title} onChange={setTitle} placeholder="Название" />
      <div style={{ fontSize: fs(11), color: s.tS }}>Тип</div>
      {cats.length > 0 && <PillSelect s={s} value={cat} onChange={setCat} options={cats} />}
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Текст записи"
        rows={5}
        style={{
          background: s.card, border: `1px solid ${s.brd}`, borderRadius: 10,
          padding: "10px 12px", color: s.text, fontFamily: B, fontSize: fs(13),
          outline: "none", width: "100%", resize: "vertical",
        }}
      />
      <Input s={s} value={themes} onChange={setThemes} placeholder="Темы через запятую (🛡️ Защита, 💰 Финансы)" />
      <Input s={s} value={source} onChange={setSource} placeholder="Источник (опционально)" />
      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : "Записать в гримуар"}
        onClick={onSubmit(async () => {
          await apiPost("/api/arcana/grimoire", {
            title: title.trim(),
            category: cat || "📝 Заметка",
            themes: themes.trim() || null,
            text: text.trim(),
            source: source.trim(),
          });
        })}
      />
    </div>
  );
}

// ═══════════════════════════════════════════════════════════════
// SessionPhotoUpload — FAB → выбор сеанса → загрузка фото в Cloudinary
// ═══════════════════════════════════════════════════════════════

export function SessionPhotoUpload({ s, onDone, mode = "session" }) {
  const isRitual = mode === "ritual";
  const listPath = isRitual ? '/api/arcana/rituals' : '/api/arcana/sessions';
  const uploadPath = (id) => isRitual
    ? `/api/arcana/rituals/${id}/photo`
    : `/api/arcana/sessions/by-slug/${id}/photo`;
  const { data, loading, error, refetch } = useApi(listPath);
  const items = useMemo(() => {
    if (loading || error) return [];
    if (isRitual) {
      return adaptRituals(data).map((r) => ({
        id: r.id,
        slug: r.id,
        title: r.name || "—",
        client: r.client || "Личный",
        firstDate: r.date || "",
        firstTripletId: r.id,
      }));
    }
    return adaptSessions(data);
  }, [data, loading, error, isRitual]);
  const sessions = items;
  const [pickedId, setPickedId] = useState(null);
  const [pickedTitle, setPickedTitle] = useState("");
  const [q, setQ] = useState("");
  const [file, setFile] = useState(null);
  const [previewUrl, setPreviewUrl] = useState(null);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef(null);

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const top = sessions.slice(0, 30);
    if (!needle) return top.slice(0, 10);
    return top.filter((x) =>
      (x.title || "").toLowerCase().includes(needle) ||
      (x.client || "").toLowerCase().includes(needle)
    ).slice(0, 10);
  }, [sessions, q]);

  const pickFile = (e) => {
    const f = e.target.files?.[0];
    if (!f) return;
    if (f.size > 5 * 1024 * 1024) {
      notify("Файл > 5 МБ");
      return;
    }
    setFile(f);
    setPreviewUrl(URL.createObjectURL(f));
  };

  const upload = async () => {
    if (!pickedId || !file || busy) return;
    setBusy(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const initData = window.Telegram?.WebApp?.initData || import.meta.env.VITE_DEV_INIT_DATA || "";
      const r = await fetch(uploadPath(pickedId), {
        method: "POST",
        headers: { "X-Telegram-Init-Data": initData },
        body: fd,
      });
      if (!r.ok) {
        const err = await r.json().catch(() => ({ detail: "error" }));
        notify("Не получилось: " + (err.detail || r.status));
        return;
      }
      try { window.Telegram?.WebApp?.HapticFeedback?.notificationOccurred?.("success"); } catch (_) {}
      onDone?.();
    } catch (err) {
      notify("Ошибка: " + err.message);
    } finally {
      setBusy(false);
    }
  };

  if (pickedId) {
    return (
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ fontSize: fs(11), color: s.tS }}>{isRitual ? "Ритуал" : "Расклад"}</div>
        <Glass s={s} style={{ padding: "10px 14px" }}>
          <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>{pickedTitle}</div>
          <div
            onClick={() => { setPickedId(null); setPickedTitle(""); setFile(null); setPreviewUrl(null); }}
            style={{ fontSize: fs(11), color: s.tS, marginTop: 4, cursor: "pointer" }}
          >
            ← выбрать другой
          </div>
        </Glass>
        <input
          ref={fileRef}
          type="file"
          accept="image/*"
          onChange={pickFile}
          style={{ display: "none" }}
        />
        {previewUrl ? (
          <Glass s={s} style={{ padding: 4 }}>
            <img
              src={previewUrl}
              alt="Превью"
              style={{ width: "100%", borderRadius: 8, display: "block" }}
            />
            <div
              onClick={() => fileRef.current?.click()}
              style={{ fontSize: fs(11), color: s.tS, padding: "6px 8px", cursor: "pointer", textAlign: "center" }}
            >
              сменить фото
            </div>
          </Glass>
        ) : (
          <Glass
            s={s}
            onClick={() => fileRef.current?.click()}
            style={{
              padding: "22px 14px", textAlign: "center",
              border: `1.5px dashed ${s.brd}`, cursor: "pointer",
            }}
          >
            <div style={{ fontSize: fs(28), marginBottom: 4 }}>📷</div>
            <div style={{ fontSize: fs(13), color: s.text }}>Выбрать фото</div>
            <div style={{ fontSize: fs(11), color: s.tS, marginTop: 2 }}>JPG/PNG, до 5 МБ</div>
          </Glass>
        )}
        <SubmitBtn
          s={s}
          disabled={!file || busy}
          label={busy ? "Отправляю..." : (isRitual ? "Привязать к ритуалу" : "Привязать к раскладу")}
          onClick={upload}
        />
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(11), color: s.tS }}>{isRitual ? "Выбери ритуал" : "Выбери расклад"}</div>
      <SearchInput s={s} value={q} onChange={setQ} placeholder={isRitual ? "Поиск по названию или клиенту" : "Поиск по вопросу или клиенту"} />
      {loading && <Empty s={s} text="Загружаю..." />}
      {error && <ErrorBox s={s} error={error} refetch={refetch} />}
      {!loading && !error && filtered.length === 0 && (
        <Empty s={s} emoji={isRitual ? "🕯️" : "🔮"} title={isRitual ? "Нет ритуалов" : "Нет раскладов"} text={isRitual ? "Сначала создай ритуал через бота." : "Сначала создай расклад через бота."} />
      )}
      {filtered.map((x) => {
        // Для сессий используем slug (бэк примет любой триплет сессии),
        // для ритуалов — id страницы.
        const id = isRitual ? (x.firstTripletId || x.id) : (x.slug || x.firstTripletId || x.id);
        if (!id) return null;
        return (
          <Glass
            key={x.slug || id}
            s={s}
            style={{ padding: "10px 14px" }}
            onClick={() => { setPickedId(id); setPickedTitle(x.title || "—"); }}
          >
            <div style={{ fontSize: fs(13), color: s.text, fontWeight: 500 }}>{x.title}</div>
            <div style={{ fontSize: fs(10), color: s.tM, marginTop: 2 }}>
              {x.client}{x.firstDate ? ` · ${x.firstDate}` : ""}
            </div>
          </Glass>
        );
      })}
    </div>
  );
}

const CLIENT_TYPES_NEW = ["🤝 Платный", "🎁 Бесплатный"];

export function ClientForm({ s, onSubmit, busy }) {
  const [name, setName] = useState("");
  const [contact, setContact] = useState("");
  const [request, setRequest] = useState("");
  const [status, setStatus] = useState("🟢 Активный");
  const [ctype, setCtype] = useState("🤝 Платный");
  const [notes, setNotes] = useState("");
  const [birthday, setBirthday] = useState("");
  const valid = name.trim().length > 0;
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
      <Input s={s} value={name} onChange={setName} placeholder="Имя" />
      <Input s={s} value={contact} onChange={setContact} placeholder="Контакт (@telegram или телефон)" />
      <Input s={s} value={request} onChange={setRequest} placeholder="Запрос / тема" />
      <div style={{ fontSize: fs(11), color: s.tS }}>День рождения</div>
      <input
        type="date"
        value={birthday}
        onChange={(e) => setBirthday(e.target.value)}
        style={{
          width: "100%", padding: "10px 12px", borderRadius: 10,
          border: `1px solid ${s.brd}`, background: s.card, color: s.text,
          fontSize: fs(13), outline: "none",
        }}
      />
      <div style={{ fontSize: fs(11), color: s.tS }}>Тип</div>
      <div style={{ display: "flex", gap: 6 }}>
        {CLIENT_TYPES_NEW.map((t) => (
          <Pill key={t} s={s} active={ctype === t} onClick={() => setCtype(t)}>{t}</Pill>
        ))}
      </div>
      <div style={{ fontSize: fs(11), color: s.tS }}>Статус</div>
      <Select
        s={s}
        value={status}
        onChange={setStatus}
        options={["🟢 Активный", "⏸ Пауза", "⛔️ Архив"]}
      />
      <div style={{ fontSize: fs(11), color: s.tS }}>Заметки</div>
      <textarea
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        placeholder="—"
        rows={3}
        style={{
          width: "100%", padding: "10px 12px", borderRadius: 10,
          border: `1px solid ${s.brd}`, background: s.card, color: s.text,
          fontSize: fs(13), fontFamily: "inherit", resize: "vertical",
        }}
      />
      <SubmitBtn
        s={s}
        disabled={!valid || busy}
        label={busy ? "Сохраняю..." : "Добавить клиента"}
        onClick={onSubmit(async () => {
          await apiPost("/api/arcana/clients", {
            name: name.trim(),
            contact,
            request,
            birthday: birthday || null,
            status,
            type: ctype,
            notes,
          });
        })}
      />
    </div>
  );
}

export function ClientEditForm({ s, client, isSelf, onSaved }) {
  const [notes, setNotes] = useState(client.notes || "");
  const [request, setRequest] = useState(client.request || "");
  const [contact, setContact] = useState(client.contact || "");
  const [ctype, setCtype] = useState(client.type_full || "🤝 Платный");
  const [birthday, setBirthday] = useState(client.birthday || "");
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      const payload = { notes, request, contact, birthday: birthday || null };
      if (!isSelf) payload.type = ctype;
      await apiPost(`/api/arcana/clients/${client.id}/edit`, payload);
      onSaved?.();
    } catch (e) {
      notify(`Не получилось: ${e.message}`);
    } finally { setBusy(false); }
  };

  return (
    <Glass s={s} style={{ padding: "12px 14px", marginBottom: 14, display: "flex", flexDirection: "column", gap: 10 }}>
      <div style={{ fontSize: fs(11), color: s.tS }}>Контакт</div>
      <Input s={s} value={contact} onChange={setContact} placeholder="@telegram или телефон" />
      <div style={{ fontSize: fs(11), color: s.tS }}>Запрос</div>
      <Input s={s} value={request} onChange={setRequest} placeholder="—" />
      <div style={{ fontSize: fs(11), color: s.tS }}>День рождения</div>
      <input
        type="date"
        value={birthday}
        onChange={(e) => setBirthday(e.target.value)}
        style={{
          width: "100%", padding: "10px 12px", borderRadius: 10,
          border: `1px solid ${s.brd}`, background: s.card, color: s.text,
          fontSize: fs(13), outline: "none",
        }}
      />
      {!isSelf && (
        <>
          <div style={{ fontSize: fs(11), color: s.tS }}>Тип</div>
          <div style={{ display: "flex", gap: 6 }}>
            {CLIENT_TYPES_NEW.map((t) => (
              <Pill key={t} s={s} active={ctype === t} onClick={() => setCtype(t)}>{t}</Pill>
            ))}
          </div>
        </>
      )}
      <div style={{ fontSize: fs(11), color: s.tS }}>Заметки</div>
      <textarea
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        rows={3}
        style={{
          width: "100%", padding: "10px 12px", borderRadius: 10,
          border: `1px solid ${s.brd}`, background: s.card, color: s.text,
          fontSize: fs(13), fontFamily: "inherit", resize: "vertical",
        }}
      />
      <SubmitBtn
        s={s}
        disabled={busy}
        label={busy ? "Сохраняю..." : "Сохранить"}
        onClick={save}
      />
    </Glass>
  );
}
