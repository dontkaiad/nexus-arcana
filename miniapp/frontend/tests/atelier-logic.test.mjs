// node --test: pure logic of the Atelier UI. All data is invented.
import test from "node:test";
import assert from "node:assert/strict";

import {
  bucketOf, colorHex, formFromItem, groupMeasurements, historyOf, itemsWord, matches, money, moneyShort,
  num, parsePrice, payloadFromForm, priceOf, seasonOf, shopFromUrl, today,
} from "../src/atelier/logic.js";

const item = (over = {}) => ({
  id: 1, type: "clothing", name: "Свитер ёлочный", brand: "Бренд-А", state: "owned", condition: null,
  seasons: [], cat_risk: [], notes: null, purchase_price: null, links: [], ...over,
});
const plain = (text) => text.replace(/\s/g, " ");

test("status section of an item", () => {
  assert.equal(bucketOf(item()), "in_use");
  assert.equal(bucketOf(item({ condition: "repair" })), "repair");
  assert.equal(bucketOf(item({ state: "wishlist", condition: "repair" })), "wishlist");
  assert.equal(bucketOf(item({ state: "archived" })), "archived");
});

test("price: paid, else cheapest link, else nothing", () => {
  const links = [{ price: 70 }, { price: null }, { price: 50 }];
  assert.equal(priceOf(item({ purchase_price: 0, links })), 0);
  assert.equal(priceOf(item({ links })), 50);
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
  assert.equal(colorHex("Чёрный"), "#1A1416");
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
  assert.deepEqual(payloadFromForm(form, { isNew: true }).payload, { type: "shoes", name: "Ботинки А", state: "owned" });
  const edit = payloadFromForm(form, { isNew: false }).payload;
  assert.equal(edit.brand, null);
  assert.deepEqual(edit.seasons, []);
  assert.ok(!("condition" in edit), "empty condition must not overwrite the server value");
});

test("wishlist payload carries priority and clears condition", () => {
  const form = formFromItem(null, { name: "x", state: "wishlist", priority: "1", condition: "repair", cat_risk: "когти, , шерсть" });
  const { payload } = payloadFromForm(form, { isNew: false });
  assert.equal(payload.priority, 1);
  assert.equal(payload.condition, null);
  assert.deepEqual(payload.cat_risk, ["когти", "шерсть"]);
});

test("link from the form", () => {
  const form = formFromItem(null, { name: "x", link_url: "https://www.example.invalid/p", link_price: "10" });
  assert.deepEqual(payloadFromForm(form, { isNew: true }).link,
    { url: "https://www.example.invalid/p", shop: "example.invalid", price: 10 });
  assert.ok(payloadFromForm({ ...form, link_url: "javascript:alert(1)" }, { isNew: true }).error);
  assert.ok(payloadFromForm({ ...form, name: " " }, { isNew: true }).error);
  assert.ok(payloadFromForm({ ...form, purchase_price: "много" }, { isNew: true }).error);
  assert.equal(shopFromUrl("не ссылка"), "");
});

test("history and measurements", () => {
  const rows = historyOf(item({ purchased_on: "2026-01-02", purchase_price: 10, created_at: "2026-02-03T10:00:00", updated_at: "2026-02-03T10:00:30" }));
  assert.deepEqual(rows.map((r) => r.what), ["куплено", "добавлено"]);
  assert.equal(plain(rows[0].when), "02.01.2026 · 10 ₽");
  const groups = groupMeasurements([
    { metric: "metric-b", value: 5, unit: "см" },
    { metric: "metric-a", value: 12.3, unit: "см" },
    { metric: "metric-a", value: 11.1, unit: "см" },
  ]);
  assert.deepEqual(groups.map((g) => [g.metric, g.delta, g.history.length]), [["metric-a", 1.2, 2], ["metric-b", null, 1]]);
});

test("season, today and plurals", () => {
  assert.equal(seasonOf(new Date(2026, 11, 7)), "winter");
  assert.equal(seasonOf(new Date(2026, 3, 1)), "spring");
  assert.equal(seasonOf(new Date(2026, 8, 1)), "autumn");
  assert.equal(today(new Date(2026, 0, 5)), "2026-01-05");
  assert.deepEqual([1, 2, 5, 11, 21].map(itemsWord), ["1 вещь", "2 вещи", "5 вещей", "11 вещей", "21 вещь"]);
});
