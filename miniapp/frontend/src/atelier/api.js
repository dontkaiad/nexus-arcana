// Same-origin calls to /api/obraz with the shared hl_session cookie.

const MESSAGES = {
  "name is empty": "Нужно название",
  "bad url": "Ссылка должна начинаться с https://",
  "text too long": "Слишком длинный текст",
  "price out of range": "Цена вне допустимого",
  "too many list entries": "Слишком много строк в списке",
  "value out of range": "Значение вне допустимого для этой единицы",
  "bad value step": "Не больше двух знаков после запятой; размер EU — целый или с половинкой",
  "type already exists": "Такое измерение уже есть",
  "item cannot be its own analog": "Вещь не может быть аналогом самой себя",
  "purchase number is taken": "Этот номер покупки уже занят",
  "purchase number is for the wishlist": "Номер покупки даётся только вещам из вишлиста",
  "bad purchase number": "Номер покупки — целое число от 1",
  "bad routine order": "Порядок в рутине — от 1 до 999",
  "choose a type first": "Сначала выбери, куда это записать",
  "already committed": "Этот черновик уже записан",
  "target exists": "Такой пункт плана уже есть",
  "bad quantity": "Сколько нужно — целое число от 1 до 1000",
  "nothing to change": "Ничего не изменилось",
  "only images": "Это не картинка",
  "empty file": "Файл пустой",
  "photo too large": "Фото больше 10 МБ",
  "no image at this link": "По ссылке нет картинки. Нужна ссылка на само фото, а не на страницу",
  "photo storage is not configured": "Хранилище фото не настроено",
  "photo upload failed": "Фото не загрузилось. Попробуй ещё раз",
};

export async function api(path, { method = "GET", body, form } = {}) {
  const response = await fetch(`/api/obraz${path}`, {
    method,
    credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : undefined,   // a FormData sets its own boundary
    body: form || (body ? JSON.stringify(body) : undefined),
  });
  if (response.status === 401) {
    window.location.replace("/");          // the page route sends the browser to the login service
    return new Promise(() => {});
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof data?.detail === "string" ? data.detail : "";
    throw new Error(MESSAGES[detail] || (response.status === 422 ? "Проверь поля" : "Не получилось. Попробуй ещё раз"));
  }
  return data;
}

/** The item's photo: a file from the device, or a direct link to an image (Cloudinary fetches it). */
export function uploadPhoto(itemId, file) {
  const form = new FormData();
  form.append("file", file);
  return api(`/items/${itemId}/photo`, { method: "POST", form });
}

export const photoFromLink = (itemId, url) => api(`/items/${itemId}/photo/url`, { method: "POST", body: { url } });
export const removePhoto = (itemId) => api(`/items/${itemId}/photo`, { method: "DELETE" });

/** Everything the screens show, in one go. */
export async function loadAll() {
  const [items, archive, rejected, summary, profile, types, measurements, looks, routines] = await Promise.all([
    api("/items"), api("/items?state=archived"), api("/items?state=rejected"), api("/summary"), api("/profile"), api("/measure-types"), api("/measurements"),
    api("/looks"), api("/routines"),
  ]);
  return {
    items: [...items.items, ...archive.items],
    summary,
    profile: profile.sections,
    measureTypes: types.types,
    measurements: measurements.measurements,
    looks: looks.looks,
    rejected: rejected.items,                 // decided against: kept apart from the wardrobe
    routines: routines.routines,
  };
}

export async function loadImport() {
  const [sources, staging, coverage, conflicts] = await Promise.all([
    api("/sources"), api("/import/staging"), api("/import/coverage"), api("/import/conflicts"),
  ]);
  return { sources: sources.sources, rows: staging.rows, coverage, conflicts: conflicts.conflicts };
}

/** The weather where the owner is now (the Mini App's widget, same login): null when it cannot be read. */
export async function weatherNow() {
  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), 4000);         // the look does not wait longer than that for the weather
  try {
    const response = await fetch("/api/weather", { credentials: "same-origin", signal: stop.signal });
    if (!response.ok) return null;
    const data = await response.json();
    return data && !data.error ? data : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
