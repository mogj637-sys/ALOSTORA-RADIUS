import assert from "node:assert/strict";
import test from "node:test";

import {
  areAllOriginalPrintEligibleCardsSelected,
  getOriginalPrintEligibleCards,
  getOriginalPrintPageSelection,
  isOriginalPrintEligible,
  reconcileOriginalPrintSelection,
  resolveOriginalPrintSelection,
} from "../src/cardSelection.js";

const now = Date.parse("2026-12-04T12:00:00.000Z");
const cards = [
  { id: "ready", status: "generated", assigned_pos_id: null, expires_at: null },
  { id: "allocated", status: "allocated", assigned_pos_id: 4, expires_at: null },
  { id: "assigned", status: "generated", assigned_pos_id: 4, expires_at: null },
  { id: "expired", status: "expired", assigned_pos_id: null, expires_at: "2026-12-03T12:00:00.000Z" },
  { id: "active", status: "active", assigned_pos_id: null, expires_at: null },
];

test("only generated, unassigned cards without an elapsed expiry are eligible", () => {
  assert.equal(isOriginalPrintEligible(cards[0], now), true);
  assert.equal(isOriginalPrintEligible(cards[1], now), false);
  assert.equal(isOriginalPrintEligible(cards[2], now), false);
  assert.equal(isOriginalPrintEligible(cards[3], now), false);
  assert.deepEqual(getOriginalPrintEligibleCards(cards, now).map((card) => card.id), ["ready"]);
});

test("a card whose expiry passed after page load is no longer eligible", () => {
  const card = { id: "expires-now", status: "generated", assigned_pos_id: null, expires_at: "2026-12-04T11:59:59.000Z" };
  assert.equal(isOriginalPrintEligible(card, now), false);
  assert.deepEqual(resolveOriginalPrintSelection([card], [card.id], now), { eligibleIds: [], rejectedCount: 1 });
});

test("future expiry remains eligible while a missing expiry is treated as unlimited", () => {
  const future = { id: "future", status: "generated", assigned_pos_id: null, expires_at: "2026-12-04T12:00:01.000Z" };
  assert.equal(isOriginalPrintEligible(future, now), true);
  assert.equal(isOriginalPrintEligible(cards[0], now), true);
});

test("invalid expiry timestamps fail closed", () => {
  const invalid = { id: "invalid", status: "generated", assigned_pos_id: null, expires_at: "not-a-date" };
  assert.equal(isOriginalPrintEligible(invalid, now), false);
  assert.deepEqual(getOriginalPrintEligibleCards([invalid], now), []);
});

test("stale or newly ineligible selections are rejected before navigation to printing", () => {
  const result = resolveOriginalPrintSelection(cards, ["ready", "expired", "missing"], now);
  assert.deepEqual(result.eligibleIds, ["ready"]);
  assert.equal(result.rejectedCount, 2);
});

test("duplicate selected IDs are normalized without creating duplicate print entries", () => {
  const result = resolveOriginalPrintSelection(cards, ["ready", "ready"], now);
  assert.deepEqual(result.eligibleIds, ["ready"]);
  assert.equal(result.rejectedCount, 0);
});

test("an empty selection cannot resolve to printable cards", () => {
  assert.deepEqual(resolveOriginalPrintSelection(cards, [], now), {
    eligibleIds: [],
    rejectedCount: 0,
  });
});

const pageWithMultipleEligibleCards = [
  cards[0],
  { id: "ready-2", status: "generated", assigned_pos_id: null, expires_at: null },
  cards[1],
  cards[3],
];

test("select-all returns only eligible cards from the current page and clears them together", () => {
  assert.deepEqual(getOriginalPrintPageSelection(pageWithMultipleEligibleCards, true, [], now), ["ready", "ready-2"]);
  assert.deepEqual(getOriginalPrintPageSelection(pageWithMultipleEligibleCards, false, [], now), []);
});

test("page select-all reflects current-page cards while retaining selections from other pages", () => {
  assert.equal(areAllOriginalPrintEligibleCardsSelected(pageWithMultipleEligibleCards, ["ready", "ready-2", "previous-page"], now), true);
  assert.equal(areAllOriginalPrintEligibleCardsSelected(pageWithMultipleEligibleCards, ["ready", "previous-page"], now), false);
  assert.equal(areAllOriginalPrintEligibleCardsSelected(cards.slice(1), ["previous-page"], now), false);
});

test("selecting the current page preserves eligible selections from previous pages", () => {
  assert.deepEqual(
    getOriginalPrintPageSelection(pageWithMultipleEligibleCards, true, ["previous-page", "ready-2"], now),
    ["previous-page", "ready", "ready-2"],
  );
});

test("clearing the current page removes only its IDs and preserves other page selections", () => {
  assert.deepEqual(
    getOriginalPrintPageSelection(pageWithMultipleEligibleCards, false, ["previous-page", "ready", "ready-2"], now),
    ["previous-page"],
  );
});


test("revalidation removes newly ineligible cards on the current page and preserves other pages", () => {
  const expiredAfterLoad = { id: "expired-now", status: "generated", assigned_pos_id: null, expires_at: "2026-12-04T11:59:59.000Z" };
  const result = reconcileOriginalPrintSelection(
    [cards[0], expiredAfterLoad],
    ["ready", "expired-now", "previous-page"],
    now,
  );
  assert.deepEqual(result, { selectedIds: ["ready", "previous-page"], rejectedCount: 1 });
});

test("revalidation deduplicates retained selections and reports every newly ineligible current-page card", () => {
  const result = reconcileOriginalPrintSelection(
    [cards[0], cards[3]],
    ["ready", "ready", "expired", "other-page"],
    now,
  );
  assert.deepEqual(result, { selectedIds: ["ready", "other-page"], rejectedCount: 1 });
});
