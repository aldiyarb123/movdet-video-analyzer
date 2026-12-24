// Action-anticipation annotation types.
// `Annotation` mirrors docs/schemas/action-anticipation/annotation.schema.json (DIP-47).
// `LabelFile` is the per-recording file read by the training loader
// src/data/aa_labels.py (DIP-53): one file per source recording.

export const ACTIONS = ["pickup", "handover", "no_event"] as const;
export const OUTCOMES = ["completed", "cancelled", "no_event", "ambiguous"] as const;
export const VISIBILITIES = ["clear", "partial_occlusion", "full_occlusion", "out_of_frame", "unknown"] as const;
export const ANNOTATION_STATUSES = ["confirmed", "ambiguous", "review_required"] as const;
export const OBJECT_CATEGORIES = ["laptop", "backpack", "suitcase"] as const;

export type AaAction = (typeof ACTIONS)[number];
export type AaOutcome = (typeof OUTCOMES)[number];
export type AaVisibility = (typeof VISIBILITIES)[number];
export type AaAnnotationStatus = (typeof ANNOTATION_STATUSES)[number];
export type AaObjectCategory = (typeof OBJECT_CATEGORIES)[number];

/** Outcomes the schema allows for each action. */
export const OUTCOMES_BY_ACTION: Record<AaAction, readonly AaOutcome[]> = {
  pickup: ["completed"],
  handover: ["completed"],
  no_event: ["cancelled", "no_event", "ambiguous"],
};

export interface Annotation {
  source_video_id: string;
  session_id: string;
  participant_ids: string[];
  object_id: string;
  object_category: AaObjectCategory;
  action: AaAction;
  /** Seconds from the start of the original recording; null for no_event. */
  contact_time: number | null;
  /** Handover only: receiver's first contact (the anticipation target). */
  receiver_contact_time?: number | null;
  completion_time: number | null;
  visibility: AaVisibility;
  outcome: AaOutcome;
  annotation_status: AaAnnotationStatus;
  giver_id?: string | null;
  receiver_id?: string | null;
  notes?: string;
}

export interface LabelFile {
  source_video_id: string;
  session_id: string;
  /**
   * DIP-68 file-level flag accepted by PUT /api/jobs/{id}/annotations: `false`
   * stores the file as a draft (events review_pending; training rejects it).
   * The annotation screen never sets it (review is annotation_status, DIP-76)
   * but keeps a value that is already in the file.
   */
  reviewed?: boolean;
  /** Annotation participant/object ID -> tracker ID of the same recording. Ground truth only. */
  track_ids: Record<string, number>;
  annotations: Annotation[];
}
