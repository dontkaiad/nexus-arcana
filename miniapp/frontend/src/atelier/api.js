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
};

export async function api(path, { method = "GET", body } = {}) {
  const response = await fetch(`/api/obraz${path}`, {
    method,
    credentials: "same-origin",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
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
