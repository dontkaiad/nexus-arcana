// node --test: pure logic of the Atelier UI. All data is invented.
import test from "node:test";
import assert from "node:assert/strict";

import {
  addTags, bucketOf, chartPoints, colorHex, paletteLine, textBlocks, wishlistOrder, formFromItem, groupMeasurements, historyOf, itemsWord, matches, money,
  moneyShort, moveIndex, num, parsePrice, payloadFromForm, priceOf, seasonOf, shopFromUrl, today, typeaheadIndex,
  bucketsOf, newItemIn, sectionTypes, commitError, enumFor, fieldLabel, groupRoutines, measureDay, promoText, draftFields, draftTitle, parseCount, retargetFields, payloadFromFields, showValue, showsCare,
  targetCandidates, targetLabel, targetsOfItem, planSections, formFromTarget, targetPayload,
} from "../src/atelier/logic.js";
import { PHOTO_MAX_BYTES, photoProblem } from "../src/atelier/logic.js";

const item = (over = {}) => ({
  id: 1, type: "clothing", name: "Свитер ёлочный", brand: "Бренд-А", state: "owned", condition: null,
  seasons: [], cat_risk: [], notes: null, purchase_price: null, links: [], ...over,
  cost: over.cost ?? (over.purchase_price === null || over.purchase_price === undefined ? null
    : { price: over.purchase_price, currency: "RUB", rub: over.purchase_price }),
});
const plain = (text) => text.replace(/\s/g, " ");

test("status section of an item", () => {
  assert.equal(bucketOf(item()), "in_use");
  assert.equal(bucketOf(item({ condition: "repair" })), "repair");
  assert.equal(bucketOf(item({ state: "wishlist", condition: "repair" })), "wishlist");
  assert.equal(bucketOf(item({ state: "archived" })), "archived");
});

test("the price of an item in rubles is the server's", () => {
  assert.equal(priceOf(item({ cost: { price: 10, currency: "EUR", rub: 900 } })), 900);
  assert.equal(priceOf(item({ cost: { price: 10, currency: "EUR", rub: null } })), null);
  assert.equal(priceOf(item()), null);
});

test("money formatting and parsing", () => {
  assert.equal(plain(money(1640.5)), "1 640,5 ₽");
  assert.equal(money(null), "—");
  assert.equal(num(10.5), "10,5");
  assert.equal(plain(moneyShort(142600)), "142,6 тыс.");
  assert.equal(parsePrice("1 640,50 ₽"), 1640.5);
  assert.equal(parsePrice("  "), null);
  assert.ok(Number.isNaN(parsePrice("дорого")));
  assert.ok(Number.isNaN(parsePrice("-5")));
});

test("colour words become swatches", () => {
  assert.equal(colorHex("Чёрный"), "#121310");
  assert.equal(colorHex("тёмно-зелёный"), "#3E4A33");
  assert.equal(colorHex("серебристый"), "#C9C5BF");
  assert.equal(colorHex("серый"), "#8A8788");
  assert.equal(colorHex("#AABBCC"), "#aabbcc");
  assert.equal(colorHex("в крапинку"), null);
  assert.equal(colorHex("url(x)"), null);
  assert.equal(colorHex(null), null);
});

test("filters", () => {
  const sweater = item({ purchase_price: 100, seasons: ["winter"], cat_risk: ["Шерсть"], notes: "подарок" });
  assert.ok(matches(sweater, { q: "елочный бренд-а подарок" }));
  assert.ok(matches(sweater, { q: "одежда", type: "clothing", min: "50", max: "100", risk: "шерсть", season: "winter" }));
  assert.ok(!matches(sweater, { season: "summer" }));
  assert.ok(matches(item(), { season: "summer" }), "no season means all year");
  assert.ok(!matches(sweater, { max: "99" }));
  assert.ok(!matches(item(), { min: "1" }), "no price cannot be inside a price range");
  assert.ok(matches(sweater, { min: "мусор" }), "unreadable bound is ignored");
  assert.ok(!matches(sweater, { risk: "-" }));
  assert.ok(!matches(sweater, { group: "care" }));
  assert.ok(matches(item({ type: "perfume" }), { group: "jewelry" }));
});

test("new item payload omits empty values, edit sends null to clear", () => {
  const form = formFromItem(null, { name: "  Ботинки А ", type: "shoes" });
  assert.deepEqual(payloadFromForm(form, { isNew: true }).payload,
    { type: "shoes", name: "Ботинки А", state: "owned", currency: "RUB" });
  const edit = payloadFromForm(form, { isNew: false }).payload;
  assert.equal(edit.brand, null);
  assert.deepEqual(edit.seasons, []);
  assert.ok(!("condition" in edit), "empty condition must not overwrite the server value");
});

test("wishlist payload carries priority and clears condition", () => {
  const form = formFromItem(null, { name: "x", state: "wishlist", priority: "1", condition: "repair", cat_risk: ["когти", "шерсть"] });
  const { payload } = payloadFromForm(form, { isNew: false });
  assert.equal(payload.priority, 1);
  assert.equal(payload.condition, null);
  assert.deepEqual(payload.cat_risk, ["когти", "шерсть"]);
});

test("link from the form", () => {
  const form = formFromItem(null, { name: "x", link_url: "https://www.example.invalid/p", link_price: "10" });
  assert.deepEqual(payloadFromForm(form, { isNew: true }).link,
    { url: "https://www.example.invalid/p", shop: "example.invalid", price: 10, currency: "RUB" });
  assert.ok(payloadFromForm({ ...form, link_url: "javascript:alert(1)" }, { isNew: true }).error);
  assert.ok(payloadFromForm({ ...form, name: " " }, { isNew: true }).error);
  assert.ok(payloadFromForm({ ...form, purchase_price: "много" }, { isNew: true }).error);
  assert.equal(shopFromUrl("не ссылка"), "");
});

test("history and measurements", () => {
  const rows = historyOf(item({ purchased_on: "2026-01-02", purchase_price: 10, created_at: "2026-02-03T10:00:00", updated_at: "2026-02-03T10:00:30" }));
  assert.deepEqual(rows.map((r) => r.what), ["куплено", "добавлено"]);
  assert.equal(plain(rows[0].when), "02.01.2026 · 10 ₽");
});

test("measurements: grouped by type in dictionary order, with the change against the previous one", () => {
  const types = [{ id: 7 }, { id: 3 }];
  const row = (type_id, value, measured_on) => ({ type_id, value, measured_on, name: `тип ${type_id}`, unit: "см" });
  const groups = groupMeasurements([row(3, 5, "2026-03-01"), row(7, 12.3, "2026-02-01"), row(7, 11.1, "2026-01-01")], types);
  assert.deepEqual(groups.map((g) => [g.name, g.delta, g.history.length]), [["тип 7", 1.2, 2], ["тип 3", null, 1]]);
});

test("chart points: dates on x, values on y, nothing for a single point", () => {
  assert.equal(chartPoints([{ measured_on: "2026-01-01", value: 5 }], 100, 50, 5), null);
  const history = [{ measured_on: "2026-01-11", value: 20 }, { measured_on: "2026-01-02", value: 10 }, { measured_on: "2026-01-01", value: 15 }];
  assert.deepEqual(chartPoints(history, 110, 50, 5), [[5, 25], [15, 45], [105, 5]]);
  const flat = [{ measured_on: "2026-02-01", value: 8 }, { measured_on: "2026-01-01", value: 8 }];
  assert.deepEqual(chartPoints(flat, 100, 50, 5), [[5, 25], [95, 25]]);
});

test("dropdown keyboard", () => {
  assert.deepEqual([moveIndex(0, "ArrowUp", 3), moveIndex(0, "ArrowDown", 3), moveIndex(2, "ArrowDown", 3)], [0, 1, 2]);
  assert.deepEqual([moveIndex(1, "Home", 3), moveIndex(1, "End", 3), moveIndex(0, "End", 0)], [0, 2, 0]);
  const labels = ["обувь", "одежда", "уход", "Ёлка"];
  assert.equal(typeaheadIndex(labels, "о", 0), 1, "one letter moves to the next match");
  assert.equal(typeaheadIndex(labels, "оо", 1), 0, "the same letter again keeps cycling");
  assert.equal(typeaheadIndex(labels, "од", 0), 1);
  assert.equal(typeaheadIndex(labels, "е", 0), 3, "ё and е are one letter");
  assert.equal(typeaheadIndex(labels, "щ", 0), -1);
});

test("typed tags", () => {
  assert.deepEqual(addTags(["Когти"], " когти,  шерсть   дыбом, "), ["Когти", "шерсть дыбом"]);
  assert.deepEqual(addTags([], "  "), []);
});

test("season, today and plurals", () => {
  assert.equal(seasonOf(new Date(2026, 11, 7)), "winter");
  assert.equal(seasonOf(new Date(2026, 3, 1)), "spring");
  assert.equal(seasonOf(new Date(2026, 8, 1)), "autumn");
  assert.equal(today(new Date(2026, 0, 5)), "2026-01-05");
  assert.deepEqual([1, 2, 5, 11, 21].map(itemsWord), ["1 вещь", "2 вещи", "5 вещей", "11 вещей", "21 вещь"]);
});


test("care fields and the purchase number are sent only when the form shows them", () => {
  const plain = formFromItem({ type: "clothing", name: "Пальто", state: "owned", seasons: [], cat_risk: [] });
  assert.equal(showsCare(plain), false);
  const sent = payloadFromForm(plain, { isNew: false }).payload;
  for (const key of ["volume", "areas", "opened_on", "purchase_no"]) assert.ok(!(key in sent), key);
  const kept = formFromItem({ type: "clothing", name: "Пальто", state: "owned", seasons: [], cat_risk: [], composition: "шерсть 100%" });
  assert.equal(payloadFromForm(kept, { isNew: false }).payload.composition, "шерсть 100%");   // an edit never clears it
  const serum = formFromItem({ type: "care", name: "Сыворотка", state: "wishlist", seasons: [], cat_risk: [], areas: ["лицо"], purchase_no: 4, routine_order: 2, trust: "needs_check" });
  const payload = payloadFromForm(serum, { isNew: false }).payload;
  assert.deepEqual([payload.areas, payload.purchase_no, payload.routine_order], [["лицо"], 4, 2]);
  assert.ok(!("trust" in payload), "trust is not shown, so it is never sent and stays as it was");
  assert.ok("error" in payloadFromForm({ ...serum, purchase_no: "три" }, { isNew: false }));
  assert.deepEqual([parseCount(""), parseCount("12")], [null, 12]);
  assert.ok(Number.isNaN(parseCount("0")));
});

test("a draft survives the editor unchanged, and edits are typed back", () => {
  const payload = { name: "Крем", purchase_price: 10.5, areas: ["лицо", "руки"], links: [{ url: "https://example.invalid" }], notes: "раз\nдва", "своё поле": "да" };
  assert.deepEqual(payloadFromFields(draftFields(payload)).payload, payload);
  const fields = draftFields({ name: "Крем", purchase_price: 1 });
  assert.deepEqual(payloadFromFields([{ ...fields[0], text: " " }, { ...fields[1], text: "2,5" }]).payload, { purchase_price: 2.5 });
  assert.ok("error" in payloadFromFields([{ key: "links", kind: "json", text: "[" }]));
});

test("why a draft was not written, in words", () => {
  assert.equal(commitError("bad type"), "не выбран тип вещи");
  assert.equal(commitError("opened_on: Input should be a valid date; links.0.price: Input should be a valid number"), "проверь поле «Вскрыто», «Ссылки»");
  assert.equal(commitError("something new"), "something new");
});

test("the raw text follows the fragment into its new target", () => {
  const fields = draftFields({ text: "хвост" });
  assert.deepEqual(payloadFromFields(retargetFields(fields, "guide")).payload, { body_md: "хвост" });
  assert.deepEqual(payloadFromFields(retargetFields(fields, "profile")).payload, { content: "хвост" });
  assert.deepEqual(payloadFromFields(retargetFields(draftFields({ text: "а", notes: "б" }), "item")).payload, { text: "а", notes: "б" });
  assert.equal(retargetFields(fields, "unmapped"), fields);
});

test("routines are grouped by how often they are done", () => {
  const groups = groupRoutines([{ id: 1, schedule_kind: "weekly" }, { id: 2, schedule_kind: null }, { id: 3, schedule_kind: "daily_am" }]);
  assert.deepEqual(groups.map((g) => [g.title, g.routines.map((r) => r.id)]),
    [["Каждое утро", [3]], ["Раз в неделю", [1]], ["Без расписания", [2]]]);
});

test("promotions, approximate dates and draft choices", () => {
  assert.equal(promoText("2026-03-05", "2026-03-05"), "акция до 05.03.2026");
  assert.equal(promoText("2026-03-05", "2026-03-06"), "акция кончилась 05.03.2026");
  assert.equal(promoText(null), "");
  assert.equal(measureDay({ measured_on: "2026-01-02", date_precision: "approx" }), "≈ 02.01.2026");
  assert.equal(measureDay({ measured_on: "2026-01-02", date_precision: "exact" }), "02.01.2026");
  assert.equal(enumFor("kind", "service").atelier, "ателье");
  assert.equal(enumFor("status", "item"), null);
  assert.equal(fieldLabel("condition", "routine"), "Когда делать");
  assert.equal(fieldLabel("condition", "item"), "Состояние");
});

test("draft titles and values in words", () => {
  assert.equal(draftTitle({ payload: { name: "Крем" } }), "Крем");
  assert.equal(draftTitle({ payload: { section: "figure" } }), "Фигура");
  assert.equal(draftTitle({ payload: {} }), "без названия");
  assert.equal(showValue([]), "—");
  assert.equal(showValue([{ url: "https://example.invalid", price: 5 }]), "Ссылка: https://example.invalid; Цена: 5");
  assert.equal(showValue({ verdict: "rejected" }), "Вердикт: отклонён");
});


test("closed lists of a draft are chosen, not typed", async () => {
  const L = await import("../src/atelier/logic.js");
  for (const key of ["type", "state", "condition", "availability", "role", "priority"]) assert.ok(L.enumFor(key, "wishlist"), key);
  assert.equal(L.enumFor("unit", "measure")["EU"], "EU");
  assert.deepEqual(Object.values(L.listFor("seasons", "look")), ["зима", "весна", "лето", "осень"]);
  assert.deepEqual(Object.keys(L.listFor("seasons", "item")), ["winter", "spring", "summer", "autumn"]);
  assert.equal(L.listFor("seasons", "guide"), null);
  for (const key of ["state", "condition", "availability", "priority", "seasons"]) assert.ok(L.TARGET_FIELDS.wishlist[key], key);
});

test("seasons and priority keep their codes in the draft", async () => {
  const L = await import("../src/atelier/logic.js");
  const fields = L.draftFields({ seasons: ["spring", "autumn"], priority: 2 });
  assert.deepEqual(L.linesOf(fields[0].text), ["spring", "autumn"]);
  assert.deepEqual(L.payloadFromFields(fields).payload, { seasons: ["spring", "autumn"], priority: 2 });
  assert.deepEqual(L.listOptions("seasons", L.SEASONS, ["fall"]).at(-1), { value: "fall", label: "fall — нет в списке" });
  assert.equal(L.showValue(["spring", "autumn"], "seasons", "item"), "весна, осень");
  assert.equal(L.showValue("owned", "state", "item"), "есть");
  assert.equal(L.showValue(1, "priority", "wishlist"), "срочно");
});

test("materials: the list, own ones from things, the current value", async () => {
  const L = await import("../src/atelier/logic.js");
  const values = L.materialOptions(["бархат", "Хлопок"], "замша").map((o) => o.value);
  assert.deepEqual(values.slice(0, 2), ["", "хлопок"]);
  assert.equal(values.length, 1 + L.MATERIALS.length + 2);
  assert.ok(values.includes("бархат") && values.includes("замша"));
  assert.ok(L.materialOptions([], "Лён").some((o) => o.value === "Лён"));
});

test("composition is saved for any thing, not only for care", async () => {
  const L = await import("../src/atelier/logic.js");
  const form = { ...L.formFromItem(null), name: "Юбка", composition: "хлопок 100%" };
  assert.equal(L.showsCare(form), false);
  assert.equal(L.payloadFromForm(form, { isNew: true }).payload.composition, "хлопок 100%");
});

test("a foreign price shows its ruble value, a sum with one is approximate", async () => {
  const L = await import("../src/atelier/logic.js");
  const plain = (text) => text.replace(/\s/g, " ");
  assert.equal(plain(L.costText({ price: 120, currency: "EUR", rub: 11400 })), "120 € ≈ 11 400 ₽");
  assert.equal(plain(L.costText({ price: 5, currency: "USD", rub: null })), "5 $");
  assert.equal(plain(L.costText({ price: 700, currency: "RUB", rub: 700 })), "700 ₽");
  assert.equal(L.costText({ price: null }), "—");
  assert.equal(L.rateNote({ rate_date: "2026-12-07" }), "курс на 07.12.2026");
  assert.equal(plain(L.sumText({ cost: 1000, approx: false, cost_other: {} })), "1 000 ₽");
  assert.equal(plain(L.sumText({ cost: 1000, approx: true, cost_other: {} })), "≈ 1 000 ₽");
  assert.equal(plain(L.sumText({ cost: 0, approx: false, cost_other: { EUR: 20 } })), "20 €");
  const total = L.totalOf([{ cost: { price: 100, currency: "RUB", rub: 100 } }, { cost: { price: 2, currency: "EUR", rub: 190 } },
    { cost: { price: 3, currency: "USD", rub: null } }, { cost: null }]);
  assert.deepEqual(total, { cost: 290, approx: true, cost_other: { USD: 3 }, unpriced: 1 });
});

test("the currency goes with the price of a form and of a draft", async () => {
  const L = await import("../src/atelier/logic.js");
  const form = L.formFromItem(null, { name: "Берет", purchase_price: "30", currency: "EUR" });
  assert.deepEqual([L.payloadFromForm(form, { isNew: true }).payload.currency, L.formFromItem(null).currency], ["EUR", "RUB"]);
  assert.equal(L.enumFor("currency", "wishlist").USD, "$");
  assert.equal(L.showValue("EUR", "currency", "item"), "€");
});

test("a price inside a draft link is edited with its currency, the rest of the link stays", async () => {
  const L = await import("../src/atelier/logic.js");
  const [field] = L.draftFields({ links: [{ url: "https://example.invalid/a", price: 10, verdict: "fits" }] });
  const priced = L.setOffer(L.setOffer(field.text, 0, "price", "20,5"), 0, "currency", "EUR");
  assert.deepEqual(L.payloadFromFields([{ ...field, text: priced }]).payload.links,
    [{ url: "https://example.invalid/a", price: 20.5, verdict: "fits", currency: "EUR" }]);
  assert.deepEqual(L.offerRows(L.setOffer(field.text, 0, "price", "")), [{ url: "https://example.invalid/a", verdict: "fits" }]);
  assert.match(L.payloadFromFields([{ ...field, text: L.setOffer(field.text, 0, "price", "€20") }]).error, /только числом/);
  for (const broken of ["[{", '{"a":1}', "[1]"]) assert.equal(L.offerRows(broken), null);
});

test("the wishlist is chosen in one place: the target of a thing follows its state", async () => {
  const L = await import("../src/atelier/logic.js");
  const fields = L.draftFields({ name: "Берет", state: "owned" });
  assert.equal(L.draftState("item", fields), "owned");
  assert.equal(L.draftState("wishlist", fields), "wishlist");        // what the commit would write
  assert.equal(L.draftState("item", L.draftFields({ name: "Берет" })), "owned");
  assert.equal(L.placeThing("item", fields, "wishlist").target, "wishlist");
  assert.equal(L.placeThing("wishlist", fields, "owned").target, "item");
  assert.equal(L.placeThing("wishlist", fields, "archived").target, "item");
  assert.equal(L.placeThing("wishlist", fields, "rejected").target, "wishlist");
  const added = L.placeThing("wishlist", L.draftFields({ name: "Берет" }), "wishlist").fields;
  assert.equal(L.payloadFromFields(added).payload.state, "wishlist");
});

test("empty fields depend on what the thing is and where it is", async () => {
  const L = await import("../src/atelier/logic.js");
  const keys = (over) => L.gapsOf(item(over)).map((f) => f.key);
  const owned = keys();
  for (const key of ["color_category", "size", "seasons", "purchased_on", "condition", "purchase_price"]) assert.ok(owned.includes(key), key);
  for (const key of ["priority", "purchase_no", "volume", "expires_on", "availability", "cat_risk", "currency", "brand"]) {
    assert.ok(!owned.includes(key), key);              // the brand is filled in the fixture
  }
  const wish = keys({ state: "wishlist" });
  assert.ok(wish.includes("priority") && wish.includes("purchase_no"));
  assert.ok(!wish.includes("purchased_on") && !wish.includes("condition"));
  const serum = keys({ type: "care" });
  assert.ok(serum.includes("volume") && serum.includes("availability") && serum.includes("composition"));
  assert.ok(!serum.includes("size") && !serum.includes("seasons") && !serum.includes("wear_notes"));
  assert.ok(!keys({ type: "accessory" }).includes("size"));
  const filled = keys({ color_category: "blue", seasons: ["winter"], purchase_price: 0, notes: "есть" });
  for (const key of ["color_category", "seasons", "purchase_price", "notes"]) assert.ok(!filled.includes(key), key);
  assert.ok(!owned.includes("color"));                 // the shade is optional: the card asks for the category
});

test("a look asks for the words around it; four seasons read as all year", async () => {
  const L = await import("../src/atelier/logic.js");
  const look = { title: "Выход", scenario: null, seasons: [], weather: "дождь", notes: "" };
  assert.deepEqual(L.lookGaps(look).map((f) => f.key), ["scenario", "seasons", "notes"]);
  assert.equal(L.seasonsText(L.ALL_YEAR), "круглый год");
  assert.equal(L.seasonsText(["winter", "spring"]), "зима, весна");
  assert.equal(L.seasonsText([]), "");
  assert.deepEqual([1, 2, 5, 21].map(L.gapsWord), ["1 пустое", "2 пустых", "5 пустых", "21 пустое"]);
});

test("one filled field becomes its own patch", async () => {
  const L = await import("../src/atelier/logic.js");
  const field = (key) => L.ITEM_FIELDS.find((f) => f.key === key);
  assert.deepEqual(L.gapPatch(field("brand"), "  Бренд-Б "), { body: { brand: "Бренд-Б" } });
  assert.deepEqual(L.gapPatch(field("brand"), "   "), {});
  assert.deepEqual(L.gapPatch(field("purchase_price"), "1 200,5", "EUR"), { body: { purchase_price: 1200.5, currency: "EUR" } });
  assert.ok(L.gapPatch(field("purchase_price"), "дорого").error);
  assert.deepEqual(L.gapPatch(field("purchase_price"), "₽"), {});
  assert.deepEqual(L.gapPatch(field("priority"), "2"), { body: { priority: 2 } });
  assert.deepEqual(L.gapPatch(field("purchase_no"), "7"), { body: { purchase_no: 7 } });
  assert.ok(L.gapPatch(field("routine_order"), "первый").error);
  assert.deepEqual(L.gapPatch(field("seasons"), []), {});
  assert.deepEqual(L.gapPatch(field("seasons"), L.ALL_YEAR), { body: { seasons: ["winter", "spring", "summer", "autumn"] } });
});

test("care and hygiene have their own section, everything else is the wardrobe", () => {
  const wardrobe = sectionTypes("");
  assert.deepEqual(wardrobe, ["clothing", "shoes", "jewelry", "perfume", "accessory"]);
  assert.deepEqual(sectionTypes("care"), ["care", "hygiene"]);
  assert.equal(sectionTypes("jewelry").includes("perfume"), true);
  const inUse = (group) => bucketsOf(group).find((b) => b.key === "in_use").label;
  assert.equal(inUse("care"), "В ходу");
  assert.equal(inUse(""), "Носится");
  assert.deepEqual(newItemIn("care"), { type: "care" });
  assert.deepEqual(newItemIn(""), {});
});

test("wardrobe targets: what a thing counts towards and what can still be counted", () => {
  const knit = { id: 1, name: "Водолазка", qty: 1, manual: true };
  const socks = { id: 2, name: "Носки мечты", qty: 1, purchase_no: 7, manual: false };
  const targets = [
    { id: 10, category: "Водолазки", spec: null, counted: [knit], buy: [] },
    { id: 11, category: "Носки", spec: "тёплые", counted: [], buy: [socks] },
  ];
  assert.equal(targetLabel(targets[0]), "Водолазки");
  assert.equal(targetLabel(targets[1]), "Носки: тёплые");
  assert.deepEqual(targetsOfItem(targets, 1).in.map((t) => t.id), [10]);
  assert.deepEqual(targetsOfItem(targets, 1).free.map((t) => t.id), [11]);
  assert.deepEqual(targetsOfItem(targets, 2).in.map((t) => t.id), [11]);
  const items = [
    item({ id: 3, name: "Шарф", state: "wishlist" }), item({ id: 1, name: "Водолазка" }),
    item({ id: 4, name: "Берет" }), item({ id: 5, name: "Старое", state: "archived" }),
    item({ id: 6, name: "Отказ", state: "rejected" }),
  ];
  assert.deepEqual(targetCandidates(targets[0], items).map((i) => i.id), [4, 3]);
});

test("the plan goes by the parts of the Atelier, a target without one last", () => {
  const plan = [
    { id: 1, category: "Чулки", type: null }, { id: 2, category: "Серьги", type: "jewelry" },
    { id: 3, category: "Боди", type: "clothing" }, { id: 4, category: "Шампунь", type: "care" },
  ];
  assert.deepEqual(planSections(plan).map((s) => [s.label, s.targets.map((t) => t.id)]),
    [["одежда", [3]], ["украшения", [2]], ["уход", [4]], ["без раздела", [1]]]);
  assert.deepEqual(planSections([]), []);
});

test("a target is made and changed from the form", () => {
  const fresh = formFromTarget(null, "jewelry");
  assert.deepEqual(fresh, { category: "", spec: "", note: "", target_qty: "1", type: "jewelry", links_note: "" });
  assert.equal(targetPayload(fresh).error, "Нужно название");
  assert.match(targetPayload({ ...fresh, category: "Серьги", target_qty: "0" }).error, /от 1 до 1000/);
  assert.match(targetPayload({ ...fresh, category: "Серьги", target_qty: "1001" }).error, /от 1 до 1000/);
  assert.deepEqual(targetPayload({ ...fresh, category: " Серьги ", target_qty: "3", spec: "  " }).body,
    { category: "Серьги", spec: null, target_qty: 3, note: null, type: "jewelry" });
  const stored = { id: 7, category: "Носки", spec: "чёрные", target_qty: 7, note: null, type: null };
  const form = formFromTarget(stored);
  assert.deepEqual(form, { category: "Носки", spec: "чёрные", note: "", target_qty: "7", type: "", links_note: "" });
  assert.equal(targetPayload(form, stored).error, "Ничего не изменилось");
  assert.deepEqual(targetPayload({ ...form, target_qty: "10", type: "clothing", spec: "" }, stored).body,
    { spec: null, target_qty: 10, type: "clothing" });
});

test("the wear block of a card in words", async () => {
  const { wearFacts, wornToday } = await import("../src/atelier/logic.js");
  assert.deepEqual(wearFacts({ count: 0 }), ["ещё не надевала"]);
  assert.deepEqual(wearFacts(null), ["ещё не надевала"]);
  const rows = wearFacts({ count: 3, last_worn_on: "2026-12-17", days_since: 2, per_wear: 1500, per_wear_approx: false });
  assert.equal(rows[0], "надевала 3 раза");
  assert.equal(rows[1], "последний раз 17.12.2026, 2 дня назад");
  assert.equal(plain(rows[2]), "один выход 1 500 ₽");
  assert.equal(wearFacts({ count: 1, last_worn_on: "2026-12-19", days_since: 0, per_wear: null })[1], "последний раз 19.12.2026, сегодня");
  assert.equal(plain(wearFacts({ count: 5, last_worn_on: "2026-12-18", days_since: 1, per_wear: 900, per_wear_approx: true })[2]), "один выход ≈ 900 ₽");
  assert.equal(wornToday({ last_worn_on: "2026-12-19" }, "2026-12-19"), true);
  assert.equal(wornToday({ last_worn_on: "2026-12-18" }, "2026-12-19"), false);
  assert.equal(wornToday(undefined, "2026-12-19"), false);
});

test("filters of the random look become a query, empty ones are left out", async () => {
  const { randomLookQuery, randomLookNote } = await import("../src/atelier/logic.js");
  assert.equal(randomLookQuery({}), "");
  assert.equal(randomLookQuery({ scenario: "  лес ", season: "winter", weather: "", gap: 0 }), "?scenario=%D0%BB%D0%B5%D1%81&season=winter&gap=0");
  assert.equal(randomLookQuery({ weather: "rain", gap: null }), "?weather=rain");
  assert.match(randomLookNote({ look: null, matching: 0 }), /образов нет/);
  assert.match(randomLookNote({ look: null, matching: 2 }), /Подходит 2/);
  assert.match(randomLookNote({ look: { id: 1 }, rested: false, gap: 7 }), /7 дней/);
  assert.equal(randomLookNote({ look: { id: 1 }, rested: true, gap: 7 }), "");
});

test("a photo is checked before it is sent: a picture, not empty, up to the size limit", () => {
  assert.equal(photoProblem(null), "Выбери фото");
  assert.equal(photoProblem({ type: "application/pdf", size: 10 }), "Это не картинка");
  assert.equal(photoProblem({ type: "image/jpeg", size: 0 }), "Файл пустой");
  assert.equal(photoProblem({ type: "image/png", size: PHOTO_MAX_BYTES + 1 }), "Фото больше 10 МБ");
  assert.equal(photoProblem({ type: "image/heic", size: PHOTO_MAX_BYTES }), "");
});

// ── #403–#408 ────────────────────────────────────────────────────────────────
import {
  BUCKETS, SEASON_KEY, formFromLook, formFromRoutine, guideGroups, keepSeasonOn, lookPayload, mdBlocks, plainLine,
  readSeasonOn, routinePayload, saleText, shortageText, splitPlan, targetNotes,
} from "../src/atelier/logic.js";

test("a thing being sold: its section, price and place; the fields are sent only while it is for sale", () => {
  assert.equal(bucketOf(item({ condition: "selling" })), "selling");
  assert.ok(BUCKETS.some((b) => b.key === "selling"));
  const selling = item({ condition: "selling", sale_price: 4500, sale_currency: "RUB", sale_where: "Авито" });
  assert.equal(plain(saleText(selling)), "4 500 ₽ · Авито");
  assert.equal(saleText(item({ sale_price: 4500 })), "");
  const form = formFromItem(selling);
  assert.equal(form.sale_price, "4500");
  assert.deepEqual(
    (({ sale_price, sale_currency, sale_where }) => ({ sale_price, sale_currency, sale_where }))(payloadFromForm(form, { isNew: false }).payload),
    { sale_price: 4500, sale_currency: "RUB", sale_where: "Авито" });
  const back = payloadFromForm({ ...form, condition: "in_use" }, { isNew: false }).payload;
  assert.ok(!("sale_price" in back) && !("sale_where" in back));
  assert.equal(payloadFromForm({ ...form, sale_price: "дорого" }, { isNew: false }).error, "Цена продажи — только число");
  assert.equal(payloadFromForm({ ...form, sale_price: "", sale_where: " " }, { isNew: false }).payload.sale_price, null);
});

test("the season switch is kept between visits and falls back to off", () => {
  const box = new Map();
  const storage = { getItem: (k) => box.get(k) ?? null, setItem: (k, v) => box.set(k, v) };
  assert.equal(readSeasonOn(storage), false);
  keepSeasonOn(storage, true);
  assert.equal(box.get(SEASON_KEY), "on");
  assert.equal(readSeasonOn(storage), true);
  keepSeasonOn(storage, false);
  assert.equal(readSeasonOn(storage), false);
  const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  assert.equal(readSeasonOn(broken), false);
  assert.doesNotThrow(() => keepSeasonOn(broken, true));
  assert.equal(readSeasonOn(null), false);
});

test("the plan: what is missing first, met points apart, both notes", () => {
  const plan = [
    { id: 1, have: 1, target_qty: 3, note: null, attrs: { links_note: "старое" } },
    { id: 2, have: 2, target_qty: 2, note: "моя", attrs: { links_note: "старое" } },
    { id: 3, have: 0, target_qty: 1, note: null, attrs: {} },
  ];
  const { open, done } = splitPlan(plan);
  assert.deepEqual([open.map((t) => t.id), done.map((t) => t.id)], [[1, 3], [2]]);
  assert.equal(shortageText(plan[0]), "нет 2 из 3");
  assert.equal(shortageText(plan[1]), "есть 2 из 2");
  assert.deepEqual(targetNotes(plan[0]), ["старое"]);
  assert.deepEqual(targetNotes(plan[1]), ["моя", "старое"]);
  assert.deepEqual(targetNotes(plan[2]), []);
});

test("a look made by hand: things, purchase numbers and words in order, blanks dropped", () => {
  const look = {
    title: "Город", scenario: null, seasons: ["autumn"], weather: null, notes: null,
    entries: [{ position: 1, item: { id: 5 }, free_text: null }, { position: 2, item: null, purchase_no: 7, free_text: "косуха" },
      { position: 3, item: null, purchase_no: null, free_text: "чёрные ботинки" }],
  };
  const form = formFromLook(look);
  assert.deepEqual(form.entries, [{ item_id: 5, free_text: "" }, { purchase_no: 7, free_text: "косуха" }, { purchase_no: null, free_text: "чёрные ботинки" }]);
  const { body } = lookPayload({ ...form, entries: [...form.entries, { free_text: "  " }] });
  assert.deepEqual(body.entries, [{ item_id: 5, free_text: null }, { purchase_no: 7, free_text: "косуха" }, { free_text: "чёрные ботинки" }]);
  assert.deepEqual(body.seasons, ["autumn"]);
  assert.equal(lookPayload({ ...form, title: " " }).error, "Нужно название");
  assert.equal(lookPayload({ ...formFromLook(null), title: "Пусто" }).error, "Добавь в образ хотя бы одну вещь");
});

test("a routine made by hand: steps renumbered, a step's thing kept, days only for «every n days»", () => {
  const form = { ...formFromRoutine(null), name: "Волосы", schedule_kind: "weekly",
    steps: [{ text: "смыть", item_id: null }, { text: " ", item_id: null }, { text: "маска", item_id: 9 }] };
  assert.deepEqual(routinePayload(form).body.steps, [{ order: 1, text: "смыть" }, { order: 2, text: "маска", item_id: 9 }]);
  assert.equal(routinePayload(form).body.every_n_days, null);
  assert.equal(routinePayload({ ...form, schedule_kind: "every_n_days", every_n_days: "3" }).body.every_n_days, 3);
  assert.equal(routinePayload({ ...form, schedule_kind: "every_n_days", every_n_days: "" }).error, "Через сколько дней — целое число");
  assert.equal(routinePayload({ ...form, name: "" }).error, "Нужно название");
  const back = formFromRoutine({ name: "Утро", schedule_kind: "daily_am", steps: [{ order: 1, text: "умыться", item_id: 2 }] });
  assert.deepEqual(back.steps, [{ text: "умыться", item_id: 2 }]);
});

test("guides by category, the uncategorised last; markdown becomes plain blocks", () => {
  const groups = guideGroups([{ id: 1, category: "уход" }, { id: 2, category: null }, { id: 3, category: "кожа" }, { id: 4, category: "уход" }]);
  assert.deepEqual(groups.map((g) => [g.name, g.guides.map((x) => x.id)]), [["кожа", [3]], ["уход", [1, 4]], ["Без категории", [2]]]);
  assert.equal(plainLine("**Важно**: не *тереть*, `30°`, [ссылка](https://example.invalid)"), "Важно: не тереть, 30°, ссылка");
  const plain = (blocks) => blocks.map(({ runs, rows, ...rest }) => (rows ? { ...rest, rows: rows.map((r) => r.map((c) => c.map((x) => x.text).join(""))) } : rest));
  assert.deepEqual(plain(mdBlocks("# Стирка\nРукой\nв холодной.\n\n- раз\n- два\n1. первое\n2) второе\n---\n> цитата\n<b>x</b>")), [
    { kind: "h", text: "Стирка" }, { kind: "p", text: "Рукой в холодной." },
    { kind: "ul", items: ["раз", "два"] }, { kind: "ol", items: ["первое", "второе"] },
    { kind: "p", text: "цитата <b>x</b>" },
  ]);
  const table = mdBlocks("Как стирать:\n| Вещь | Режим |\n|---|:---:|\n| **Кожа** | не стирать |\n| Хлопок | 30° |\n- **важно:** наизнанку");
  assert.deepEqual(plain(table), [
    { kind: "p", text: "Как стирать:" },
    { kind: "table", rows: [["Вещь", "Режим"], ["Кожа", "не стирать"], ["Хлопок", "30°"]] },
    { kind: "ul", items: ["важно: наизнанку"] },
  ]);
  assert.deepEqual(table[1].rows[1][0], [{ bold: true, text: "Кожа" }]);
  assert.deepEqual(table[2].runs[0], [{ bold: true, text: "важно:" }, { bold: false, text: " наизнанку" }]);
  assert.deepEqual(mdBlocks(""), []);
});

// ── #410, #411 ───────────────────────────────────────────────────────────────
import { similarQuery, similarText } from "../src/atelier/logic.js";

test("the similar-things check asks by name, type and colour, and names a wanted thing", () => {
  assert.equal(similarQuery({ name: " ", type: "clothing" }), "");
  assert.equal(decodeURIComponent(similarQuery({ name: "Бомбер хаки", type: "clothing", color: " хаки " })),
    "?name=Бомбер+хаки&type=clothing&color=хаки");
  assert.equal(similarQuery({ name: "Боди", type: "", color: "" }), "?name=%D0%91%D0%BE%D0%B4%D0%B8");
  assert.equal(similarText([{ name: "Боди", state: "owned" }, { name: "Боди хаки", state: "wishlist" }]), "Боди, Боди хаки (вишлист)");
});

test("the import's note on a target is edited, removed, and sent only when it changed", () => {
  const target = { id: 1, category: "Верх", spec: null, target_qty: 2, note: null, type: "clothing", attrs: { links_note: "старое" } };
  const form = formFromTarget(target);
  assert.equal(form.links_note, "старое");
  assert.equal(targetPayload(form, target).error, "Ничего не изменилось");
  assert.deepEqual(targetPayload({ ...form, links_note: " " }, target).body, { links_note: null });
  assert.deepEqual(targetPayload({ ...form, links_note: "новое" }, target).body, { links_note: "новое" });
  assert.deepEqual(targetNotes({ note: "моя", attrs: { links_note: "из импорта" } }), ["моя", "из импорта"]);
});


test("brand colour names get their swatches; a palette line splits into role, colours and note", () => {
  assert.equal(colorHex("Void black"), "#0B0C0A");
  assert.equal(colorHex("Khaki dim"), "#4A4A32");
  assert.equal(colorHex("Khaki"), "#A9A77C");
  assert.equal(colorHex("Teal (петроль)"), "#0F7C78");
  assert.equal(colorHex("серебро"), "#C9C5BF");
  const line = paletteLine("База: Void black, Khaki, Khaki dim (низ, верхняя одежда, обувь)");
  assert.equal(line.role, "База");
  assert.deepEqual(line.colors.map((c) => c.hex), ["#0B0C0A", "#A9A77C", "#4A4A32"]);
  assert.equal(line.note, "низ, верхняя одежда, обувь");
  assert.deepEqual(paletteLine("Не берём: Bone и светлое").colors.map((c) => c.name), ["Bone", "светлое"]);
  assert.deepEqual(paletteLine("хаки").colors.map((c) => c.hex), ["#A9A77C"]);
  const face = paletteLine("Цвет у лица: Burgundy, Teal (петроль): топы, боди, майки");
  assert.deepEqual(face.colors.map((c) => c.name), ["Burgundy", "Teal (петроль)"]);
  assert.equal(face.note, "топы, боди, майки");
  const mark = paletteLine("Метка бренда: Turquoise (мелко и не у лица: сигил на кармане, манжете, подкладке)");
  assert.deepEqual(mark.colors.map((c) => c.name), ["Turquoise"]);     // a colon inside the bracket does not cut it
  assert.equal(mark.note, "мелко и не у лица: сигил на кармане, манжете, подкладке");
  const metal = paletteLine("Металл: серебро, сталь, одна фактура на образ");
  assert.deepEqual(metal.colors.map((c) => c.name), ["серебро", "сталь"]);
  assert.equal(metal.note, "одна фактура на образ");
});

test("text blocks: a Markdown table becomes rows, bold stays marked, no HTML", () => {
  const blocks = textBlocks("| Роль | Где |\n|---|---|\n| База | Низ |\n\n**Правило:** чёрное <b>низом</b>");
  assert.equal(blocks.length, 2);
  assert.equal(blocks[0].kind, "table");
  assert.deepEqual(blocks[0].rows.map((r) => r.map((c) => c[0].text)), [["Роль", "Где"], ["База", "Низ"]]);
  assert.deepEqual(blocks[1].runs, [{ bold: true, text: "Правило:" }, { bold: false, text: " чёрное <b>низом</b>" }]);
});


test("wishlist order: high, middle, not decided, low; newest first inside", () => {
  const rows = [{ id: 1, priority: 3 }, { id: 2, priority: null }, { id: 3, priority: 1 }, { id: 4, priority: 2 }, { id: 5 }];
  assert.deepEqual([...rows].sort(wishlistOrder).map((r) => r.id), [3, 4, 5, 2, 1]);
});

test("a colour category gives the swatch and leads the colour text; the shade follows", async () => {
  const L = await import("../src/atelier/logic.js");
  assert.equal(L.itemHex({ color_category: "black", color: "еле видная бордовая клетка" }), "#0B0C0A");
  assert.equal(L.itemHex({ color_category: "multi" }), null);
  assert.equal(L.itemHex({ color: "хаки" }), "#A9A77C");          // no category yet: the colour word
  assert.equal(L.colorText({ color_category: "black", color: "чёрный, еле видная бордовая клетка" }),
    "чёрный · чёрный, еле видная бордовая клетка");
  assert.equal(L.colorText({ color_category: "black", color: "Чёрный" }), "чёрный");
  assert.equal(L.colorText({ color_category: "graphite" }), "графит");
  assert.equal(L.colorText({ color: "графит" }), "графит");
  assert.equal(L.colorLabel("nope"), "");
  const form = L.formFromItem({ name: "x", color_category: "petrol", color: "глубокий" });
  assert.equal(form.color_category, "petrol");
  assert.equal(L.payloadFromForm(form, { isNew: false }).payload.color_category, "petrol");
  assert.equal(L.payloadFromForm({ ...form, color_category: "" }, { isNew: false }).payload.color_category, null);
  assert.equal(new Set(L.COLOR_CATEGORIES.map(([code]) => code)).size, L.COLOR_CATEGORIES.length);
});

// ── today: slots, weather, the care calendar, the four sections ─────────────
import {
  slotOf, swapOptions, lookLines, weatherCode, fittingLooks, routineDue, carePart, careDay, careWeek, offCalendar, weekdayOf, addDays,
  sectionOf, SCREENS, SECTIONS,
} from "../src/atelier/logic.js";

test("a thing's slot comes from its type and the words of its name", () => {
  assert.equal(slotOf(item({ name: "Майка бордо" })), "база");
  assert.equal(slotOf(item({ name: "Боди Тучка" })), "база");
  assert.equal(slotOf(item({ name: "Рубашка хаки" })), "верх");
  assert.equal(slotOf(item({ name: "Карго хаки" })), "низ");
  assert.equal(slotOf(item({ name: "Чёрные мом-джинсы" })), "низ");
  assert.equal(slotOf(item({ name: "Джинсовка" })), "слой");
  assert.equal(slotOf(item({ name: "Колготки в сетку" })), "ноги");
  assert.equal(slotOf(item({ name: "Спортивный топ" })), "база");
  assert.equal(slotOf(item({ name: "Топливо" })), "");
  assert.equal(slotOf(item({ type: "shoes", name: "Ботинки" })), "обувь");
  assert.equal(slotOf(item({ type: "care", name: "Крем" })), "");
});

test("any owned thing at hand of the same slot can stand in; the thing itself comes first", () => {
  const tee = item({ id: 1, name: "Футболка Пончик" });
  const tank = item({ id: 2, name: "Майка Рыжик" });
  const sold = item({ id: 3, name: "Майка Тучка", condition: "selling" });
  const skirt = item({ id: 4, name: "Юбка" });
  assert.deepEqual(swapOptions(tee, [tee, tank, sold, skirt]).map((i) => i.id), [1, 2]);
  const wanted = item({ id: 5, name: "Майка новая", state: "wishlist" });
  assert.deepEqual(swapOptions(wanted, [tee, tank, wanted]).map((i) => i.id), [2, 1]);
});

test("a look's lines: a thing to buy is replaced from the wardrobe, a pick cycles the options", () => {
  const tee = item({ id: 1, name: "Футболка" });
  const tank = item({ id: 2, name: "Майка" });
  const look = { entries: [{ item: { id: 9, name: "Майка мечты", type: "clothing", state: "wishlist" } }, { item: null, free_text: "одна цепь" }] };
  const [first, second] = lookLines(look, [tee, tank]);
  assert.equal(first.shown.id, 2);
  assert.ok(first.swapped);
  assert.equal(second.missing, false);                    // a line of free text is a note, not a missing thing
  assert.equal(second.text, "одна цепь");
  assert.equal(lookLines(look, [tee, tank], { 0: 1 })[0].shown.id, 1);
});

test("a look's choice: two layers, two bottoms or two pairs of shoes are one line with the other as an option", () => {
  const cargo = item({ id: 8, name: "Карго хаки" });
  const tank = item({ id: 15, name: "Майка с горлом" });
  const shirt = item({ id: 13, name: "Рубашка чёрная" });
  const softshell = item({ id: 6, name: "Софтшелл Тучка" });
  const bomber = item({ id: 5, name: "Хаки бомбер" });
  const thermal = item({ id: 66, name: "Термобельё: леггинсы" });
  const look = { title: "Урбекс", entries: [cargo, tank, shirt, softshell, bomber, thermal].map((i) => ({ item: i })) };
  const lines = lookLines(look, [cargo, tank, shirt, softshell, bomber, thermal]);
  assert.deepEqual(lines.map((l) => l.shown.id), [8, 15, 13, 6, 66]);  // tops layer, the two jackets are a choice
  const layer = lines.find((l) => l.slot === "слой");
  assert.ok(layer.merged && !layer.swapped);
  assert.deepEqual(layer.options.slice(0, 2).map((o) => o.id), [6, 5]);
  assert.equal(slotOf(thermal), "под низ");              // thermal underwear sits under the cargo, not instead of it
  // a sports top on the list: the tank stands for it until it is bought, then the top comes first by itself
  const sport = item({ id: 88, name: "Спортивный топ Пончик", state: "wishlist" });
  const urbex = { title: "Урбекс", entries: [cargo, sport, tank, shirt].map((i) => ({ item: i })) };
  const before = lookLines(urbex, [cargo, sport, tank, shirt]);
  assert.deepEqual(before.map((l) => l.shown.id), [8, 15, 13]);
  assert.ok(!before[1].swapped && before[1].merged);
  const bought = { ...sport, state: "owned" };
  assert.equal(lookLines({ ...urbex, entries: [cargo, bought, tank, shirt].map((i) => ({ item: i })) }, [cargo, bought, tank, shirt])[1].shown.id, 88);
});

test("a rough day takes no fine thing as a stand-in; gloves stand in for gloves", () => {
  const fine = item({ id: 36, name: "Боди Пончик", wear_notes: "Лучшая роль — как топ, в бар и на вечер", care_notes: "Руками, как лифчик" });
  const tank = item({ id: 15, name: "Майка с горлом" });
  const wanted = item({ id: 74, name: "Плотные боди", state: "wishlist" });
  const urbex = { title: "Урбекс", entries: [{ item: wanted }] };
  assert.equal(lookLines(urbex, [fine, tank, wanted])[0].shown.id, 15);
  assert.deepEqual(lookLines(urbex, [fine, tank, wanted])[0].options.map((o) => o.id), [15]);
  const bar = { title: "Панк-бар", entries: [{ item: wanted }] };
  assert.equal(lookLines(bar, [fine, tank, wanted])[0].options.length, 2);
  const leather = item({ id: 80, type: "accessory", name: "Кожаные перчатки без пальцев на заказ", state: "wishlist" });
  const warm = item({ id: 25, type: "accessory", name: "Перчатки без пальцев, тёплые зимние" });
  const belt = item({ id: 52, type: "accessory", name: "Ремень с люверсами" });
  assert.deepEqual(swapOptions(leather, [leather, warm, belt]).map((i) => i.id), [25]);
});

test("where a thing is worn: a filter, the form, and no home or gym thing as a stand-in outside", async () => {
  const { PLACES, placesText } = await import("../src/atelier/logic.js");
  assert.deepEqual(Object.keys(PLACES), ["city", "home", "outdoor", "gym"]);
  const homeTee = item({ id: 200, name: "Футболка Тучка", places: ["home"] });
  const tank = item({ id: 15, name: "Майка Пончик", places: ["city", "outdoor"] });
  const plainTee = item({ id: 3, name: "Футболка Рыжик" });
  assert.equal(placesText(tank), "город, лес и урбекс");
  assert.ok(matches(homeTee, { place: "home" }) && !matches(tank, { place: "home" }));
  assert.ok(matches(plainTee, { place: "-" }) && !matches(homeTee, { place: "-" }));
  assert.deepEqual(payloadFromForm(formFromItem(homeTee), { isNew: false }).payload.places, ["home"]);
  const wanted = item({ id: 74, name: "Майка мечты", state: "wishlist" });
  const city = { title: "Город", entries: [{ item: wanted }] };
  assert.deepEqual(lookLines(city, [homeTee, tank, plainTee, wanted])[0].options.map((o) => o.id), [15, 3]);
});

test("weather rules: a range by degrees, rain keeps denim off and leather first, the weather adds a layer and a shirt", async () => {
  const { weatherRule } = await import("../src/atelier/logic.js");
  assert.equal(weatherRule({ temp: -6, kind: "snow", code: 73 }).rule.title, "от −10 до −3");
  assert.equal(weatherRule({ temp: -6, kind: "snow", code: 73 }).wet, null);
  assert.equal(weatherRule({ temp: 0, kind: "snow", code: 73 }).wet.title, "мокрый снег");
  assert.equal(weatherRule({ temp: 25, kind: "clear", code: 0 }).rule.title, "выше +20");
  assert.equal(weatherRule({ temp: 8, kind: "rain", code: 65 }).wet.title, "ливень");
  assert.equal(weatherRule(null), null);
  const denim = item({ id: 4, name: "Чёрная джинсовка" });
  const leather = item({ id: 2, name: "Кожаная оверсайз куртка" });
  const softshell = item({ id: 6, name: "Софтшелл Тучка" });
  const tank = item({ id: 15, name: "Майка Пончик" });
  const shirt = item({ id: 13, name: "Рубашка чёрная" });
  const all = [denim, leather, softshell, tank, shirt];
  const look = { title: "Город", entries: [{ item: denim }, { item: tank }] };
  const rain = lookLines(look, all, {}, weatherRule({ temp: 8, kind: "rain", code: 61 }));
  assert.equal(rain[0].shown.id, 2);                      // denim gets wet: leather first
  assert.ok(rain[0].swapped && rain[0].wetNote);
  assert.ok(!rain[0].options.some((o) => o.id === 4));
  assert.deepEqual(rain.filter((l) => l.added).map((l) => [l.slot, l.shown.id]), [["верх", 13]]);
  const downpour = lookLines(look, all, {}, weatherRule({ temp: 8, kind: "rain", code: 65 }));
  assert.deepEqual(downpour[0].options.map((o) => o.id), [2]);  // no softshell in a downpour
  const bare = { title: "Город", entries: [{ item: tank }] };
  const cold = lookLines(bare, all, {}, weatherRule({ temp: 2, kind: "cloudy", code: 3 }));
  assert.deepEqual(cold.filter((l) => l.added).map((l) => [l.slot, l.shown.id]), [["слой", 2]]);
  assert.equal(lookLines(bare, all).length, 1);          // no weather, nothing added
});

test("the buy queue: urgent, next, and the rest waits", async () => {
  const { buyQueue, nextBuy } = await import("../src/atelier/logic.js");
  const bra = { id: 235, name: "Лифчик Тучка", type: "clothing", priority: 1 };
  const boots = { id: 85, name: "Ботинки Пончик", type: "shoes", priority: 2 };
  const towel = { id: 101, name: "Полотенце", type: "accessory", priority: null };
  assert.deepEqual(buyQueue([bra, boots, towel]).map((t) => [t.title, t.wishes.map((w) => w.id)]),
    [["Купить срочно", [235]], ["Следом", [85]]]);
  assert.deepEqual(buyQueue([towel]), []);
  const summary = { targets: [{ id: 1, have: 0, target_qty: 1, buy: [{ id: 85 }] }], missing: { wishlist: [boots, bra] } };
  assert.equal(nextBuy(summary).item.id, 235);            // urgent first, even before what the plan waits for
});

test("care queue: what ran out first, a replacement rises when hers runs low, the rest waits", async () => {
  const { careQueue, careKind, buyQueue, priorityText } = await import("../src/atelier/logic.js");
  const nivea = { id: 211, type: "hygiene", state: "owned", name: "Антиперспирант Тучка", availability: "running_low" };
  const mask = { id: 41, type: "care", state: "owned", name: "Маска Пончик", availability: "out" };
  const paste = { id: 226, type: "hygiene", state: "owned", name: "Зубная паста Рыжик", availability: "in_stock" };
  const dry = { id: 94, type: "hygiene", state: "wishlist", name: "Dry 7 Regular (утренний антиперспирант)", priority: 2 };
  const elmex = { id: 134, type: "hygiene", state: "wishlist", name: "Зубная паста Пончик", priority: 2 };
  const cleanser = { id: 110, type: "care", state: "wishlist", name: "Гель для умывания", priority: 1 };
  const patch = { id: 115, type: "care", state: "wishlist", name: "Патчи", priority: 3 };
  assert.equal(careKind(dry), "антиперспирант");
  const tiers = careQueue([dry, elmex, cleanser, patch], [nivea, mask, paste]);
  assert.deepEqual(tiers.map((t) => [t.key, t.wishes.map((w) => w.id)]),
    [["out", [41]], ["low", [211]], ["urgent", [94, 110]], ["later", [134]]]);
  assert.deepEqual(buyQueue([dry, cleanser, patch]), []);   // care has its own queue
  assert.equal(priorityText(elmex), "когда закончится");
  assert.equal(priorityText({ type: "shoes", priority: 2 }), "следом");
});

test("weather → a look's weather code", () => {
  assert.equal(weatherCode({ temp: -6, kind: "snow" }), "cold");
  assert.equal(weatherCode({ temp: 8, kind: "cloudy" }), "cool");
  assert.equal(weatherCode({ temp: 8, kind: "rain" }), "rain");
  assert.equal(weatherCode({ temp: 20, kind: "clear" }), "warm");
  assert.equal(weatherCode({ temp: 30, kind: "clear" }), "hot");
  assert.equal(weatherCode(null), "");
});

test("looks for the weather, or for the season when none names it", () => {
  const frost = { id: 1, seasons: ["winter"], weather: "мороз" };
  const any = { id: 2, seasons: [], weather: "" };
  const summer = { id: 3, seasons: ["summer"], weather: "тепло" };
  assert.deepEqual(fittingLooks([frost, any, summer], { season: "winter", weather: "cold" }).map((l) => l.id), [1]);
  assert.deepEqual(fittingLooks([any, summer], { season: "winter", weather: "cold" }).map((l) => l.id), [2]);
});

test("the care calendar: daily every day, every N days on a rhythm, weekly on Sunday, monthly on the first Sunday", () => {
  const am = { id: 1, name: "Утро", schedule_kind: "daily_am", steps: [] };
  const day = { id: 2, name: "Днём", schedule_kind: null, periodicity: "в течение дня", steps: [] };
  const hair = { id: 3, name: "Голова", schedule_kind: "every_n_days", every_n_days: 3, steps: [] };
  const week = { id: 4, name: "Неделя", schedule_kind: "weekly", steps: [] };
  const month = { id: 5, name: "Месяц", schedule_kind: "monthly", steps: [] };
  const rare = { id: 6, name: "Реже", schedule_kind: "rare", steps: [] };
  assert.equal(weekdayOf("2026-12-21"), 0);               // Monday
  assert.equal(weekdayOf("2026-12-27"), 6);
  assert.equal(carePart(day), "день");
  const dueDays = Array.from({ length: 9 }, (_, n) => addDays("2026-12-21", n)).filter((d) => routineDue(hair, d));
  assert.equal(dueDays.length, 3);
  assert.equal(routineDue(week, "2026-12-27"), true);
  assert.equal(routineDue(week, "2026-12-26"), false);
  assert.equal(routineDue(month, "2027-01-03"), true);
  assert.equal(routineDue(month, "2026-12-27"), false);
  assert.equal(routineDue(rare, "2026-12-27"), false);
  assert.deepEqual(careDay([am, day, week], "2026-12-27").map((g) => g.part), ["утро", "день", "по графику"]);
  const ahead = careWeek([am, hair, week], "2026-12-21");
  assert.equal(ahead.length, 7);
  assert.equal(ahead[6].weekday, "вс");
  assert.ok(ahead[6].routines.some((r) => r.id === 4));
  assert.ok(ahead.every((d) => !d.routines.some((r) => r.id === 1)));
  assert.deepEqual(offCalendar([am, day, rare]).map((r) => r.id), [6]);
});

test("measurements: a journal by date, newest first, values in dictionary order", async () => {
  const { measureJournal } = await import("../src/atelier/logic.js");
  const types = [{ id: 1, name: "рост" }, { id: 2, name: "талия" }];
  const rows = [
    { id: 5, type_id: 2, name: "талия", value: 70, measured_on: "2026-09-01" },
    { id: 4, type_id: 1, name: "рост", value: 160, measured_on: "2026-09-01" },
    { id: 3, type_id: 2, name: "талия", value: 72, measured_on: "2026-03-01", date_precision: "approx" },
  ];
  const journal = measureJournal(rows, types);
  assert.deepEqual(journal.map((d) => d.date), ["2026-09-01", "2026-03-01"]);
  assert.deepEqual(journal[0].rows.map((r) => r.name), ["рост", "талия"]);
  assert.equal(journal[1].approx, true);
  assert.deepEqual(measureJournal([], types), []);
});

test("four sections hold every screen", () => {
  assert.equal(SECTIONS.length, 4);
  for (const screen of ["items", "looks", "wishlist", "profile", "measurements", "routines", "guides", "summary", "me"]) {
    assert.ok(SCREENS.includes(screen), screen);
  }
  assert.equal(sectionOf("wishlist"), "buy");
  assert.ok(!SCREENS.includes("plan"));                  // the plan lives inside «Купить» now
  assert.ok(!SCREENS.includes("import"));
  assert.equal(sectionOf("looks"), "wardrobe");
  assert.equal(sectionOf("measurements"), "me");
});

test("buy next: what the plan waits for first, in the server's order; care is never offered", async () => {
  const { nextBuy } = await import("../src/atelier/logic.js");
  const boots = { id: 85, name: "Ботинки Тучка", type: "shoes", priority: 1 };
  const jeans = { id: 77, name: "Джинсы Пончик", type: "clothing", priority: 2 };
  const cream = { id: 5, name: "Крем", type: "care", priority: 1 };
  const free = { id: 9, name: "Шарф", type: "accessory", priority: 1 };
  const targets = [
    { id: 10, category: "Джинсы", target_qty: 2, have: 1, buy: [{ id: 77 }] },
    { id: 15, category: "Обувь", target_qty: 6, have: 1, buy: [{ id: 85 }] },
  ];
  const got = nextBuy({ targets, missing: { wishlist: [cream, free, boots, jeans] } });
  assert.equal(got.item.id, 85);
  assert.equal(got.target.id, 15);
  assert.equal(nextBuy({ targets: [], missing: { wishlist: [cream, free] } }).item.id, 9);
  assert.equal(nextBuy({ targets: [], missing: { wishlist: [cream] } }), null);
});


test("a belt stands in for a belt, not a tie; clothes swap within their slot", async () => {
  const { swapOptions } = await import("../src/atelier/logic.js");
  const belt = item({ id: 1, type: "accessory", name: "Ремень с люверсами", state: "wishlist" });
  const tie = item({ id: 2, type: "accessory", name: "Галстук бордо" });
  const belt2 = item({ id: 3, type: "accessory", name: "Ремень гладкий" });
  assert.deepEqual(swapOptions(belt, [tie, belt2]).map((i) => i.id), [3]);
  assert.deepEqual(swapOptions(belt, [tie]).map((i) => i.id), []);
});

test("an occasion is kept when nothing for it is wearable: urbex never turns into an interview", async () => {
  const { fittingLooks, namesOccasion } = await import("../src/atelier/logic.js");
  const urbex = { id: 7, title: "Урбекс", scenario: "Урбекс", seasons: [] };
  const work = { id: 13, title: "Работа, собеседование", scenario: "", seasons: [] };
  const bar = { id: 9, title: "Панк-бар", scenario: "", seasons: [] };
  assert.deepEqual(fittingLooks([urbex, work], { scenario: "урбекс" }).map((l) => l.id), [7]);
  assert.deepEqual(fittingLooks([work], { scenario: "урбекс" }), []);
  assert.ok(namesOccasion(bar, "бар"));
  assert.ok(namesOccasion(work, "работа"));
  assert.ok(namesOccasion(work, ""));
});

test("the wishlist by the plan: points with wishes lead in the wishlist's order, the rest is outside the plan", async () => {
  const { wishGroups } = await import("../src/atelier/logic.js");
  const boots = { id: 85, name: "Ботинки" }, jeans = { id: 77, name: "Джинсы" }, scarf = { id: 9, name: "Шарф" };
  const targets = [
    { id: 10, have: 1, target_qty: 2, buy: [{ id: 77 }] },
    { id: 15, have: 1, target_qty: 6, buy: [{ id: 85 }] },
    { id: 21, have: 0, target_qty: 2, buy: [] },
    { id: 30, have: 3, target_qty: 3, buy: [{ id: 9 }] },               // met: not a group, its wish is outside
  ];
  const { groups, rest } = wishGroups([boots, jeans, scarf], targets);
  assert.deepEqual(groups.map((g) => g.target.id), [15, 10, 21]);
  assert.deepEqual(groups[0].wishes.map((w) => w.id), [85]);
  assert.deepEqual(rest.map((w) => w.id), [9]);
  assert.deepEqual(wishGroups([boots], targets, { filtered: true }).groups.map((g) => g.target.id), [15]);
});

test("two shirts in a look are a choice; a shirt under a sweatshirt stays a layer", async () => {
  const { weatherRule } = await import("../src/atelier/logic.js");
  const khaki = item({ id: 13, name: "Рубашка хаки" });
  const black = item({ id: 14, name: "Рубашка чёрная" });
  const sweat = item({ id: 154, name: "Свитшот графит" });
  const tank = item({ id: 15, name: "Майка Пончик" });
  const look = { title: "Работа", entries: [tank, khaki, black].map((i) => ({ item: i })) };
  const lines = lookLines(look, [tank, khaki, black]);
  assert.deepEqual(lines.map((l) => l.shown.id), [15, 13]);
  assert.ok(lines[1].merged);
  const layered = { title: "Работа", entries: [tank, khaki, sweat].map((i) => ({ item: i })) };
  assert.deepEqual(lookLines(layered, [tank, khaki, sweat]).map((l) => l.shown.id), [15, 13, 154]);
  // at −6 the look's leather jacket gives way to First, which the cold rule asks for; on a rough day it stays
  const leather = item({ id: 2, name: "Кожаная оверсайз куртка" });
  const first = item({ id: 1, name: "Косуха First" });
  const work = { title: "Работа", entries: [tank, leather].map((i) => ({ item: i })) };
  const cold = weatherRule({ temp: -6, kind: "cloudy", code: 3 });
  const layer = lookLines(work, [tank, leather, first], {}, cold)[1];
  assert.equal(layer.shown.id, 1);
  assert.ok(layer.swapped && layer.weatherNote);
  const forest = { title: "Лес", entries: [tank, leather].map((i) => ({ item: i })) };
  assert.equal(lookLines(forest, [tank, leather, first], {}, cold)[1].shown.id, 2);
  assert.equal(lookLines(work, [tank, leather, first], {}, weatherRule({ temp: 2, kind: "cloudy", code: 3 }))[1].shown.id, 2);
});

test("a step «по ситуации» is never a miss; the period switch adds its steps to the parts of the day", async () => {
  const { situational, careTally, periodRoutine, periodOn, periodParts } = await import("../src/atelier/logic.js");
  assert.ok(situational({ text: "Выходишь на улицу: SPF" }));
  assert.ok(situational({ text: "Масло для кутикулы, когда руки сохнут." }));
  assert.ok(!situational({ text: "Зубы щёткой с пастой" }));
  const morning = { id: 1, name: "Утро", schedule_kind: "daily_am", steps: [{ order: 1, text: "Зубы" }, { order: 2, text: "Выходишь на улицу: SPF" }] };
  const period = { id: 9, name: "В месячные дни", schedule_kind: "rare", attrs: {},
    steps: [{ order: 1, text: "Утро: свежая прокладка" }, { order: 2, text: "День: менять каждые 3–4 часа" },
      { order: 3, text: "Вечер: душ" }, { order: 4, text: "На ночь: ночная" }] };
  const day = "2026-12-21";
  assert.deepEqual(careTally([morning, period], day, () => false), { due: 1, made: 0 });
  assert.deepEqual(careTally([morning, period], day, (id, order) => id === 1), { due: 1, made: 1 });
  assert.equal(periodRoutine([morning, period]).id, 9);
  assert.ok(!offCalendar([morning, period]).length);
  assert.deepEqual(careDay([morning, period], day).map((g) => g.part), ["утро"]);
  const on = { ...period, attrs: { on_since: day } };
  assert.ok(periodOn(on, day) && !periodOn(on, addDays(day, -1)));
  assert.deepEqual(careDay([morning, on], day).map((g) => [g.part, g.routines.length]), [["утро", 2], ["день", 1], ["вечер", 1]]);
  assert.deepEqual(periodParts(on).find((p) => p.part === "вечер").routine.steps.map((s) => [s.order, s.text]), [[3, "душ"], [4, "На ночь: ночная"]]);
  assert.deepEqual(careTally([morning, on], day, () => false), { due: 5, made: 0 });
});

test("a thermal top is a base of its own or goes under a hoodie, never under a tank; the cold adds thermal leggings", async () => {
  const { weatherRule } = await import("../src/atelier/logic.js");
  const cargo = item({ id: 7, name: "Карго чёрные" });
  const tank = item({ id: 15, name: "Майка с горлом" });
  const thermoTop = item({ id: 65, name: "Термобельё: кофта без горла" });
  const leggings = item({ id: 66, name: "Термобельё: леггинсы" });
  const first = item({ id: 1, name: "Косуха First" });
  const hoodie = item({ id: 154, name: "Свитшот графитовый" });
  const all = [cargo, tank, thermoTop, leggings, first, hoodie];
  const open = { title: "Город, холод", entries: [cargo, tank, first, thermoTop].map((i) => ({ item: i })) };
  const lines = lookLines(open, all);
  const bases = lines.filter((l) => l.slot === "база");
  assert.deepEqual(bases.map((l) => [l.shown.id, l.options.map((o) => o.id)]), [[65, [65]]]);   // the thermal top alone
  assert.ok(!lines.some((l) => l.shown?.id === 15));
  assert.deepEqual(swapOptions(thermoTop, all).map((i) => i.id), [65]);      // a tank never stands in for it
  const under = { title: "Город", entries: [cargo, thermoTop, hoodie].map((i) => ({ item: i })) };
  assert.deepEqual(lookLines(under, all).map((l) => [l.slot, l.shown.id]), [["низ", 7], ["под верх", 65], ["верх", 154]]);
  const cold = lookLines(open, all, {}, weatherRule({ temp: -6, kind: "cloudy", code: 3 }));
  assert.ok(cold.some((l) => l.added && l.shown.id === 66 && l.slot === "под низ"));
  assert.ok(!lookLines(open, all, {}, weatherRule({ temp: 1, kind: "cloudy", code: 3 })).some((l) => l.shown?.id === 66));
});

test("a two-tone thing has a circle of its colours; a print of unnamed colours has its own mark", async () => {
  const { itemColors } = await import("../src/atelier/logic.js");
  assert.deepEqual(itemColors({ color_category: "multi", color: "чёрно-белая" }).colors.length, 2);
  assert.deepEqual(itemColors({ color_category: "multi", color: "петроль / кость (bone), пополам" }).colors, ["#0F5F63", "#EDE7DA"]);
  assert.deepEqual(itemColors({ color_category: "multi", color: "яркий принт" }), { colors: [], print: true });
  assert.deepEqual(itemColors({ color_category: "black", color: "" }), { colors: ["#0B0C0A"], print: false });
  assert.deepEqual(itemColors({ color: "" }), { colors: [], print: false });
});

test("her layering words decide where a thing stands in: under-only needs a layer over it, over-only a base under it", async () => {
  const { layerRule } = await import("../src/atelier/logic.js");
  const holed = item({ id: 162, name: "Боди-майка чёрное", wear_notes: "Только под слоем, который закрывает грудь: корсет, застёгнутая рубашка." });
  const racer = item({ id: 151, name: "Майка-борцовка петроль", wear_notes: "Носить под расстёгнутой рубашкой или курткой." });
  const tank = item({ id: 15, name: "Майка с горлом" });
  const fine = item({ id: 160, name: "Кофта в мелкую сетку", wear_notes: "Только поверх слоя, не на голый лифчик." });
  const hoodie = item({ id: 149, name: "Худи чёрное" });
  const cargo = item({ id: 7, name: "Карго чёрные" });
  assert.deepEqual([holed, racer, fine, tank].map(layerRule), ["hidden", "under", "over", ""]);
  const wanted = item({ id: 74, name: "Плотные боди", state: "wishlist" });
  const bare = { title: "Город", entries: [cargo, wanted].map((i) => ({ item: i })) };
  assert.deepEqual(lookLines(bare, [cargo, wanted, holed, racer, tank]).find((l) => l.slot === "база").options.map((o) => o.id), [15]);
  const jacket = item({ id: 2, name: "Кожаная оверсайз куртка" });
  const layered = { title: "Город", entries: [cargo, wanted, jacket].map((i) => ({ item: i })) };
  assert.deepEqual(lookLines(layered, [cargo, wanted, holed, racer, tank, jacket]).find((l) => l.slot === "база").options.map((o) => o.id), [15, 151]);
  const wantedTop = item({ id: 90, name: "Худи бордо", state: "wishlist" });
  const noBase = { title: "Город", entries: [cargo, wantedTop].map((i) => ({ item: i })) };
  assert.deepEqual(lookLines(noBase, [cargo, wantedTop, fine, hoodie]).find((l) => l.slot === "верх").options.map((o) => o.id), [149]);
  const withBase = { title: "Город", entries: [cargo, tank, wantedTop].map((i) => ({ item: i })) };
  assert.ok(lookLines(withBase, [cargo, tank, wantedTop, fine, hoodie]).find((l) => l.slot === "верх").options.some((o) => o.id === 160));
});
