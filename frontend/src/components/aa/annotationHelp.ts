// DIP-62 usability fix (D10, D11): short "how to mark a moment" card, shown on the
// first visit to the annotation screen in this browser and reopened on request.

export const ANNOTATION_HELP_KEY = "motionscope.aa.annotationHelpSeen";

type Store = Pick<Storage, "getItem" | "setItem">;

function defaultStore(): Store | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** Shown until dismissed; if storage is unavailable it is shown every time (never hidden by accident). */
export function shouldShowAnnotationHelp(store: Store | null = defaultStore()): boolean {
  try {
    return store?.getItem(ANNOTATION_HELP_KEY) !== "1";
  } catch {
    return true;
  }
}

export function dismissAnnotationHelp(store: Store | null = defaultStore()): void {
  try {
    store?.setItem(ANNOTATION_HELP_KEY, "1");
  } catch {
    // Only a convenience; the card is shown again next time.
  }
}

export const ANNOTATION_HELP_STEPS: readonly string[] = [
  "Find the moment in the video. Use ← and → to move one frame at a time.",
  "Under Add an event, choose Pick up an item, Hand over an item or No event.",
  "Choose the people and the item. Use Set = frame N to mark the current frame.",
  "Choose Save events, or open Recording details and export to download the labels.",
];
