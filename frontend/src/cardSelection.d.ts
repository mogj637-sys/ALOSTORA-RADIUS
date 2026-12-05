export type OriginalPrintCard = {
  id: string;
  status: string;
  assigned_pos_id: number | null;
  expires_at: string | null;
};

export function isOriginalPrintEligible(card: OriginalPrintCard, now?: number): boolean;
export function getOriginalPrintEligibleCards<T extends OriginalPrintCard>(cards: T[], now?: number): T[];
export function resolveOriginalPrintSelection(
  cards: OriginalPrintCard[],
  selectedIds: string[],
  now?: number,
): { eligibleIds: string[]; rejectedCount: number };

export function areAllOriginalPrintEligibleCardsSelected(
  cards: OriginalPrintCard[],
  selectedIds: string[],
  now?: number,
): boolean;
export function getOriginalPrintPageSelection(
  cards: OriginalPrintCard[],
  checked: boolean,
  selectedIds?: string[],
  now?: number,
): string[];

export function reconcileOriginalPrintSelection(
  cards: OriginalPrintCard[],
  selectedIds: string[],
  now?: number,
): { selectedIds: string[]; rejectedCount: number };
