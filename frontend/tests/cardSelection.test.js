import assert from "node:assert/strict";
import test from "node:test";

import {
  areAllOriginalPrintEligibleCardsSelected,
  getOriginalPrintEligibleCards,
  getOriginalPrintPageSelection,
  isOriginalPrintEligible,
  resolveOriginalPrintSelection,
} from "../src/cardSelection.js";

const cards = [
  { id: "ready", status: "generated", assigned_pos_id: null },
  { id: "allocated", status: "allocated", assigned_pos_id: 4 },
  { id: "assigned", status: "generated", assigned_pos_id: 4 },
  { id: "expired", status: "expired", assigned_pos_id: null },
  { id: "active", status: "active", assigned_pos_id: null },
];

test("only generated, unassigned cards are eligible for original printing", () => {
  assert.equal(isOriginalPrintEligible(cards[0]), true);
  assert.equal(isOriginalPrintEligible(cards[1]), false);
  assert.equal(isOriginalPrintEligible(cards[2]), false);
  assert.equal(isOriginalPrintEligible(cards[3]), false);
  assert.deepEqual(getOriginalPrintEligibleCards(cards).map((card) => card.id), ["ready"]);
});

test("bulk selection is restricted to eligible cards on the current page", () => {
  const selected = getOriginalPrintEligibleCards(cards).map((card) => card.id);
  assert.deepEqual(selected, ["ready"]);
});

test("stale or newly ineligible selections are rejected before navigation to printing", () => {
  const result = resolveOriginalPrintSelection(cards, ["ready", "expired", "missing"]);
  assert.deepEqual(result.eligibleIds, ["ready"]);
  assert.equal(result.rejectedCount, 2);
});

test("duplicate selected IDs are normalized without creating duplicate print entries", () => {
  const result = resolveOriginalPrintSelection(cards, ["ready", "ready"]);
  assert.deepEqual(result.eligibleIds, ["ready"]);
  assert.equal(result.rejectedCount, 0);
});

test("an empty selection cannot resolve to printable cards", () => {
  assert.deepEqual(resolveOriginalPrintSelection(cards, []), {
    eligibleIds: [],
    rejectedCount: 0,
  });
});

const pageWithMultipleEligibleCards = [
  cards[0],
  { id: "ready-2", status: "generated", assigned_pos_id: null },
  cards[1],
  cards[3],
];

test("select-all returns only eligible cards from the current page and clears them together", () => {
  assert.deepEqual(getOriginalPrintPageSelection(pageWithMultipleEligibleCards, true), ["ready", "ready-2"]);
  assert.deepEqual(getOriginalPrintPageSelection(pageWithMultipleEligibleCards, false), []);
});

test("page select-all reflects current-page cards while retaining selections from other pages", () => {
  assert.equal(areAllOriginalPrintEligibleCardsSelected(pageWithMultipleEligibleCards, ["ready", "ready-2", "previous-page"]), true);
  assert.equal(areAllOriginalPrintEligibleCardsSelected(pageWithMultipleEligibleCards, ["ready", "previous-page"]), false);
  assert.equal(areAllOriginalPrintEligibleCardsSelected(cards.slice(1), ["previous-page"]), false);
});

test("selecting the current page preserves eligible selections from previous pages", () => {
  assert.deepEqual(
    getOriginalPrintPageSelection(pageWithMultipleEligibleCards, true, ["previous-page", "ready-2"]),
    ["previous-page", "ready", "ready-2"],
  );
});

test("clearing the current page removes only its IDs and preserves other page selections", () => {
  assert.deepEqual(
    getOriginalPrintPageSelection(pageWithMultipleEligibleCards, false, ["previous-page", "ready", "ready-2"]),
    ["previous-page"],
  );
});
