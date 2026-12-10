// Installed GRU models: GET /api/anticipation/models (DIP-58, src/backend/app.py).
// metadata_valid means manifest/checksum validation passed; weights load on first use.

import { ApiError, isRecord, readJson, request } from "../http";
import type { HorizonS } from "../jobs";

export const SCORE_KIND = "softmax_score_not_verified_probability";

export type ModelEntry =
  | {
      model_id: string;
      state: "metadata_valid";
      model_version: string;
      schema_version: string;
      horizons_s: HorizonS[];
      score_kind: typeof SCORE_KIND;
    }
  | { model_id: string; state: "unavailable"; error_code: string };

export interface ModelsResponse {
  models: ModelEntry[];
  state: "available" | "model_unavailable";
}

export async function listAnticipationModels(): Promise<ModelsResponse> {
  const data = await readJson(await request("/anticipation/models"));
  if (!isRecord(data) || !Array.isArray(data.models) || typeof data.state !== "string") {
    throw new ApiError("invalid_response", "API returned an invalid model list.");
  }
  return data as unknown as ModelsResponse;
}
