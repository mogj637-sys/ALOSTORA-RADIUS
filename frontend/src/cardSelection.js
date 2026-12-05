export function isOriginalPrintEligible(card, now = Date.now()) {
  if (card?.status !== "generated" || card?.assigned_pos_id !== null) return false;
  if (card.expires_at == null) return true;

  const expiresAt = Date.parse(card.expires_at);
  return Number.isFinite(expiresAt) && expiresAt > now;
}

export function getOriginalPrintEligibleCards(cards, now = Date.now()) {
  return cards.filter((card) => isOriginalPrintEligible(card, now));
}

/**
 * Resolves a selection against the currently loaded page.
 * Missing IDs and cards that are no longer eligible are rejected together.
 */
export function resolveOriginalPrintSelection(cards, selectedIds, now = Date.now()) {
  const requestedIds = [...new Set(selectedIds)];
  const requested = new Set(requestedIds);
  const selectedCards = cards.filter((card) => requested.has(card.id));
  const eligibleCards = selectedCards.filter((card) => isOriginalPrintEligible(card, now));

  return {
    eligibleIds: eligibleCards.map((card) => card.id),
    rejectedCount: requestedIds.length - eligibleCards.length,
  };
}

/**
 * True when every eligible card on the current page is selected.
 * Selections retained from other pages do not affect the page checkbox.
 */
export function areAllOriginalPrintEligibleCardsSelected(cards, selectedIds, now = Date.now()) {
  const eligibleIds = getOriginalPrintEligibleCards(cards, now).map((card) => card.id);
  if (eligibleIds.length === 0) return false;

  const selected = new Set(selectedIds);
  return eligibleIds.every((id) => selected.has(id));
}

/**
 * Updates only the current page while retaining selections from other pages.
 * Unchecking the page also removes any stale selection belonging to that page.
 */
export function getOriginalPrintPageSelection(cards, checked, selectedIds = [], now = Date.now()) {
  const currentPageIds = new Set(cards.map((card) => card.id));
  const nextSelection = new Set(selectedIds.filter((id) => !currentPageIds.has(id)));

  if (checked) {
    for (const card of getOriginalPrintEligibleCards(cards, now)) {
      nextSelection.add(card.id);
    }
  }

  return [...nextSelection];
}


/**
 * Revalidates selected cards on the currently loaded page while retaining
 * selections from other pages, whose records are not loaded here.
 */
export function reconcileOriginalPrintSelection(cards, selectedIds, now = Date.now()) {
  const requestedIds = [...new Set(selectedIds)];
  const currentPage = new Map(cards.map((card) => [card.id, card]));
  const retainedIds = [];
  let rejectedCount = 0;

  for (const id of requestedIds) {
    const card = currentPage.get(id);
    if (!card) {
      retainedIds.push(id);
    } else if (isOriginalPrintEligible(card, now)) {
      retainedIds.push(id);
    } else {
      rejectedCount += 1;
    }
  }

  return { selectedIds: retainedIds, rejectedCount };
}
