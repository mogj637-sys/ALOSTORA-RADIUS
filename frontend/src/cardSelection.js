export function isOriginalPrintEligible(card) {
  return card?.status === "generated" && card?.assigned_pos_id === null;
}

export function getOriginalPrintEligibleCards(cards) {
  return cards.filter(isOriginalPrintEligible);
}

/**
 * Resolves a selection against the currently loaded page.
 * Missing IDs and cards that are no longer eligible are rejected together.
 */
export function resolveOriginalPrintSelection(cards, selectedIds) {
  const requestedIds = [...new Set(selectedIds)];
  const requested = new Set(requestedIds);
  const selectedCards = cards.filter((card) => requested.has(card.id));
  const eligibleCards = selectedCards.filter(isOriginalPrintEligible);

  return {
    eligibleIds: eligibleCards.map((card) => card.id),
    rejectedCount: requestedIds.length - eligibleCards.length,
  };
}

/**
 * True only when every eligible card on the current page, and no stale ID,
 * is present in the current selection.
 */
export function areAllOriginalPrintEligibleCardsSelected(cards, selectedIds) {
  const eligibleIds = getOriginalPrintEligibleCards(cards).map((card) => card.id);
  if (eligibleIds.length === 0 || selectedIds.length !== eligibleIds.length) return false;

  const selected = new Set(selectedIds);
  return selected.size === eligibleIds.length && eligibleIds.every((id) => selected.has(id));
}

/**
 * Builds a page-scoped select-all result. Clearing the page checkbox clears
 * the page selection; selecting it never includes assigned or ineligible cards.
 */
export function getOriginalPrintPageSelection(cards, checked) {
  return checked ? getOriginalPrintEligibleCards(cards).map((card) => card.id) : [];
}
