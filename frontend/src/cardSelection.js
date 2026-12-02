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
 * True when every eligible card on the current page is selected.
 * Selections retained from other pages do not affect the page checkbox.
 */
export function areAllOriginalPrintEligibleCardsSelected(cards, selectedIds) {
  const eligibleIds = getOriginalPrintEligibleCards(cards).map((card) => card.id);
  if (eligibleIds.length === 0) return false;

  const selected = new Set(selectedIds);
  return eligibleIds.every((id) => selected.has(id));
}

/**
 * Updates only the current page while retaining selections from other pages.
 * Unchecking the page also removes any stale selection belonging to that page.
 */
export function getOriginalPrintPageSelection(cards, checked, selectedIds = []) {
  const currentPageIds = new Set(cards.map((card) => card.id));
  const nextSelection = new Set(selectedIds.filter((id) => !currentPageIds.has(id)));

  if (checked) {
    for (const card of getOriginalPrintEligibleCards(cards)) {
      nextSelection.add(card.id);
    }
  }

  return [...nextSelection];
}
