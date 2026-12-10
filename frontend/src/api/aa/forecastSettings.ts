// Forecast mode settings (DIP-55): form state, conversion to the backend
// FeatureSettings/AnticipationSettings, client-side checks that mirror
// src/backend/schemas.py, local persistence and readable backend errors.

import { ApiError } from "../http";
import type {
  AnalysisSettings,
  AnalysisSettingsInput,
  HorizonS,
  InferenceDevice,
  TargetClass,
} from "../jobs";
import { ALERT_LIMITS, DEFAULT_ALERT_SETTINGS, type AlertSettings } from "./alerts";
import type { ForecastAction } from "./forecasts";
import type { ModelEntry, ModelsResponse } from "./models";

export type ForecastSource = "file" | "camera";

export const TARGET_CLASSES: readonly TargetClass[] = ["laptop", "backpack", "suitcase"];
export const HORIZONS: readonly HorizonS[] = [0.5, 1, 2];
export const DEVICES: readonly InferenceDevice[] = ["cpu", "mps", "cuda:0"];
export const ACTIONS: readonly ForecastAction[] = ["pickup", "handover"];
export const DEFAULT_MODEL_ID = "action-gru-v1";

export interface ForecastForm {
  featuresEnabled: boolean;
  anticipationEnabled: boolean;
  targetClasses: TargetClass[];
  modelId: string;
  /** GRU device (settings.anticipation.device). */
  device: InferenceDevice;
  horizons: HorizonS[];
  /** Display filter only: never sent to the backend, which scores both actions. */
  displayActions: ForecastAction[];
  /** DIP-60 persistent alerts and clips (sent as settings.alerts only when enabled). */
  alerts: AlertSettings;
}

/** Off by default so job creation keeps working on a backend without DIP-52/58. */
export const DEFAULT_FORECAST_FORM: ForecastForm = {
  featuresEnabled: false,
  anticipationEnabled: false,
  targetClasses: [...TARGET_CLASSES],
  modelId: DEFAULT_MODEL_ID,
  device: "cpu",
  horizons: [1],
  displayActions: [...ACTIONS],
  alerts: { ...DEFAULT_ALERT_SETTINGS },
};

/** Classes the detector must track for the selected forecast targets. */
export function requiredClasses(form: ForecastForm): string[] {
  return form.featuresEnabled ? ["person", ...form.targetClasses] : [];
}

/** Detector classes with person and the target objects added when features are on. */
export function withForecastClasses(classes: string[], form: ForecastForm): string[] {
  const result = [...classes];
  for (const name of requiredClasses(form)) if (!result.includes(name)) result.push(name);
  return result;
}

/**
 * Backend settings. When forecasting is off the features/anticipation keys are
 * omitted entirely, so an older backend (extra="forbid") still accepts the job.
 */
export function buildAnalysisSettings(base: AnalysisSettingsInput, form: ForecastForm): AnalysisSettingsInput {
  const rest: AnalysisSettingsInput = { ...base };
  delete rest.features;
  delete rest.anticipation;
  if (!form.featuresEnabled && !form.anticipationEnabled && !form.alerts.enabled) return rest;
  const settings: AnalysisSettingsInput = {
    ...rest,
    classes: withForecastClasses(rest.classes, { ...form, featuresEnabled: true }),
    features: { enabled: true, target_classes: [...form.targetClasses] },
  };
  if (form.anticipationEnabled) {
    settings.anticipation = {
      enabled: true,
      model_id: form.modelId.trim(),
      device: form.device,
      horizons_s: [...new Set(form.horizons)].sort((a, b) => a - b),
    };
  }
  // Alerts default to disabled; the key is omitted unless they are switched on.
  if (form.alerts.enabled) settings.alerts = { ...form.alerts, enabled: true };
  return settings;
}

export interface FormCheck {
  errors: string[];
  warnings: string[];
}

export interface FormContext {
  source: ForecastSource;
  /** GET /api/health processor; file jobs need "pipeline" for features. */
  processor?: string | null;
  models?: ModelsResponse | null;
}

const MODEL_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]*$/;

export function selectedModel(form: ForecastForm, models?: ModelsResponse | null): ModelEntry | undefined {
  return models?.models.find((model) => model.model_id === form.modelId);
}

/** Horizons the selected model was trained for; all schema horizons when unknown. */
export function availableHorizons(form: ForecastForm, models?: ModelsResponse | null): readonly HorizonS[] {
  const model = selectedModel(form, models);
  return model?.state === "metadata_valid" ? HORIZONS.filter((h) => model.horizons_s.includes(h)) : HORIZONS;
}

export function checkForecastForm(form: ForecastForm, context: FormContext): FormCheck {
  const errors: string[] = [];
  const warnings: string[] = [];
  if (!form.featuresEnabled && !form.anticipationEnabled && !form.alerts.enabled) return { errors, warnings };
  if (form.alerts.enabled) checkAlerts(form, errors, warnings);

  if (form.anticipationEnabled && !form.featuresEnabled) {
    errors.push("Forecasting requires feature extraction.");
  }
  if (form.targetClasses.length === 0) errors.push("Select at least one target object (laptop, backpack or suitcase).");
  if (context.source === "file" && context.processor === "stub") {
    errors.push("Feature extraction requires MOVDET_PROCESSOR=pipeline; this backend runs stub.");
  }

  if (form.anticipationEnabled) {
    if (!MODEL_ID.test(form.modelId.trim()) || form.modelId.trim().length > 64) {
      errors.push("Model ID must be an installed model name (letters, digits, '_', '.', '-').");
    }
    if (form.horizons.length === 0) errors.push("Select at least one forecast horizon.");
    if (form.horizons.some((h) => !HORIZONS.includes(h))) errors.push("Horizons must be 0.5, 1 or 2 s.");

    const model = selectedModel(form, context.models);
    if (model?.state === "metadata_valid") {
      const missing = form.horizons.filter((h) => !model.horizons_s.includes(h));
      if (missing.length) {
        errors.push(`Model ${model.model_id} has no ${missing.join(", ")} s horizon; it supports ${model.horizons_s.join(", ")} s.`);
      }
    } else if (model?.state === "unavailable") {
      warnings.push(`Model ${model.model_id} is installed but unusable (${model.error_code}); the backend will refuse it (HTTP 503).`);
    } else if (context.models) {
      warnings.push("No trained GRU model with this ID is installed; the backend will refuse forecasting (HTTP 503 model_not_found).");
    }
    if (form.displayActions.length === 0) warnings.push("Both actions are hidden by the display filter.");
  }
  return { errors, warnings };
}

function inRange(value: number, [low, high]: readonly [number, number]): boolean {
  return Number.isFinite(value) && value >= low && value <= high;
}

/** Mirrors AlertSettings in src/backend/alert_models.py. */
function checkAlerts(form: ForecastForm, errors: string[], warnings: string[]): void {
  const a = form.alerts;
  if (!form.anticipationEnabled) errors.push("Alerts require forecasting (anticipation).");
  if (a.actions.length === 0) errors.push("Select at least one alert action.");
  if (a.object_classes.length === 0) errors.push("Select at least one alert object class.");
  if (new Set(a.actions).size !== a.actions.length || new Set(a.object_classes).size !== a.object_classes.length) {
    errors.push("Alert actions and object classes must be unique.");
  }
  const ranges: Array<[keyof typeof ALERT_LIMITS, string]> = [
    ["min_score", "Minimum score"],
    ["grouping_window_s", "Grouping window"],
    ["pre_roll_s", "Pre-roll"],
    ["post_roll_s", "Post-roll"],
    ["max_clip_s", "Maximum clip length"],
  ];
  for (const [field, label] of ranges) {
    const [low, high] = ALERT_LIMITS[field];
    if (!inRange(a[field], ALERT_LIMITS[field])) errors.push(`${label} must be between ${low} and ${high}.`);
  }
  if (a.max_clip_s < a.pre_roll_s + a.post_roll_s) {
    errors.push("Maximum clip length must cover pre-roll + post-roll.");
  }
  const untracked = a.object_classes.filter((name) => !form.targetClasses.includes(name));
  if (untracked.length) warnings.push(`Alert objects not among the forecast targets: ${untracked.join(", ")}; no alerts will be saved for them.`);
}

/** Form values from settings stored with a job or camera (to reuse them). */
export function formFromSettings(settings: AnalysisSettings, current: ForecastForm): ForecastForm {
  const features = settings.features;
  const anticipation = settings.anticipation;
  return {
    ...current,
    featuresEnabled: features?.enabled === true,
    anticipationEnabled: anticipation?.enabled === true,
    targetClasses: features?.target_classes?.length ? [...features.target_classes] : current.targetClasses,
    modelId: anticipation?.model_id ?? current.modelId,
    device: anticipation?.device ?? current.device,
    horizons: anticipation?.horizons_s?.length ? [...anticipation.horizons_s] : current.horizons,
    alerts: settings.alerts ? { ...DEFAULT_ALERT_SETTINGS, ...settings.alerts } : { ...current.alerts, enabled: false },
  };
}

const STORAGE_PREFIX = "motionscope.forecastSettings.";

function pickList<T>(value: unknown, allowed: readonly T[], fallback: T[]): T[] {
  return Array.isArray(value) ? allowed.filter((item) => value.includes(item)) : fallback;
}

/** Restore the last form for a source; invalid stored values fall back to defaults. */
export function loadForecastForm(source: ForecastSource): ForecastForm {
  let raw: unknown;
  try {
    raw = JSON.parse(localStorage.getItem(STORAGE_PREFIX + source) ?? "null");
  } catch {
    raw = null;
  }
  if (typeof raw !== "object" || raw === null) return { ...DEFAULT_FORECAST_FORM };
  const stored = raw as Partial<Record<keyof ForecastForm, unknown>>;
  const d = DEFAULT_FORECAST_FORM;
  return {
    featuresEnabled: typeof stored.featuresEnabled === "boolean" ? stored.featuresEnabled : d.featuresEnabled,
    anticipationEnabled: typeof stored.anticipationEnabled === "boolean" ? stored.anticipationEnabled : d.anticipationEnabled,
    targetClasses: pickList(stored.targetClasses, TARGET_CLASSES, d.targetClasses),
    modelId: typeof stored.modelId === "string" && stored.modelId ? stored.modelId : d.modelId,
    device: DEVICES.find((device) => device === stored.device) ?? d.device,
    horizons: pickList(stored.horizons, HORIZONS, d.horizons),
    displayActions: pickList(stored.displayActions, ACTIONS, d.displayActions),
    alerts: loadAlerts(stored.alerts),
  };
}

function loadAlerts(value: unknown): AlertSettings {
  const d = DEFAULT_ALERT_SETTINGS;
  if (typeof value !== "object" || value === null) return { ...d };
  const v = value as Partial<Record<keyof AlertSettings, unknown>>;
  const num = (x: unknown, fallback: number) => (typeof x === "number" && Number.isFinite(x) ? x : fallback);
  return {
    enabled: typeof v.enabled === "boolean" ? v.enabled : d.enabled,
    actions: pickList(v.actions, ACTIONS, d.actions),
    object_classes: pickList(v.object_classes, TARGET_CLASSES, d.object_classes),
    min_score: num(v.min_score, d.min_score),
    grouping_window_s: num(v.grouping_window_s, d.grouping_window_s),
    save_clips: typeof v.save_clips === "boolean" ? v.save_clips : d.save_clips,
    pre_roll_s: num(v.pre_roll_s, d.pre_roll_s),
    post_roll_s: num(v.post_roll_s, d.post_roll_s),
    max_clip_s: num(v.max_clip_s, d.max_clip_s),
  };
}

export function saveForecastForm(source: ForecastSource, form: ForecastForm): void {
  try {
    localStorage.setItem(STORAGE_PREFIX + source, JSON.stringify(form));
  } catch {
    // Storage may be unavailable; settings are then not restored.
  }
}

const BASE_KEY = "motionscope.analysisSettings";
const SOURCE_KEY = "motionscope.forecastSource";

/** Detector settings of the upload form (classes, confidence, tracker, motion). */
export function loadAnalysisBase(): AnalysisSettingsInput | null {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(BASE_KEY) ?? "null");
    if (typeof raw !== "object" || raw === null) return null;
    const value = raw as Partial<AnalysisSettingsInput>;
    if (!Array.isArray(value.classes) || typeof value.confidence !== "number" || !value.motion) return null;
    return {
      classes: value.classes.filter((name): name is string => typeof name === "string"),
      confidence: value.confidence,
      tracker: value.tracker === "botsort" ? "botsort" : "bytetrack",
      motion: value.motion,
    };
  } catch {
    return null;
  }
}

export function saveAnalysisBase(settings: AnalysisSettingsInput): void {
  const { classes, confidence, tracker, motion } = settings;
  try {
    localStorage.setItem(BASE_KEY, JSON.stringify({ classes, confidence, tracker, motion }));
  } catch {
    // Ignore unavailable storage.
  }
}

/** Store a job's settings so the upload form opens with them (reuse). */
export function reuseSettings(settings: AnalysisSettings): void {
  saveAnalysisBase(settings);
  saveForecastForm("file", formFromSettings(settings, loadForecastForm("file")));
  saveForecastSource("file");
}

export function loadForecastSource(): ForecastSource {
  try {
    return localStorage.getItem(SOURCE_KEY) === "camera" ? "camera" : "file";
  } catch {
    return "file";
  }
}

export function saveForecastSource(source: ForecastSource): void {
  try {
    localStorage.setItem(SOURCE_KEY, source);
  } catch {
    // Ignore unavailable storage.
  }
}

const CODE_MESSAGES: Record<string, string> = {
  model_not_found: "No trained GRU model is installed on the server. Turn forecasting off or install the DIP-57 artifact.",
  invalid_model_id: "The model ID is not a configured model directory.",
  invalid_manifest: "The installed GRU manifest is incompatible (schema, features, normalization or horizons).",
  untrained_artifact: "The installed model is a test fixture and cannot produce forecasts.",
  weights_missing: "The installed model has no weights file.",
  invalid_weights: "The installed model weights cannot be read.",
  weights_hash_mismatch: "The installed model weights do not match their checksum.",
  incompatible_extractor: "The feature settings differ from those the model was trained with.",
  unsupported_horizon: "The selected horizon is not available in this model.",
  device_unavailable: "The selected inference device is not available on the server. Choose cpu.",
  ml_dependencies_missing: "The server has no ML dependencies installed for GRU inference.",
  incompatible_weights: "The model weights do not fit the declared architecture or device.",
  inference_failed: "GRU inference failed on the selected device.",
  worker_start_failed: "The camera worker could not start.",
  jpeg_encoding_failed: "The camera frame could not be encoded.",
  source_unavailable: "The camera source cannot be opened or read (no device or stream); the worker keeps retrying.",
  capture_worker_stopped: "The camera capture worker stopped.",
  worker_channel_closed: "The camera worker connection closed.",
  worker_exited: "The camera worker exited.",
};

export function describeCode(code: string): string {
  return CODE_MESSAGES[code] ?? code;
}

/** Readable message for errors of job/camera creation with forecast settings. */
export function describeForecastError(error: unknown, source: ForecastSource): string {
  if (!(error instanceof ApiError)) return error instanceof Error ? error.message : "Request failed.";
  if (error.kind === "network") return error.message;
  if (error.status === 503 && error.code) return `${describeCode(error.code)} (HTTP 503, ${error.code})`;
  if (error.status === 422) return `The backend rejected the settings: ${error.message}`;
  if (source === "camera" && error.status === 404) return "This camera source is not configured on the server.";
  if (source === "camera" && error.status === 409) return "Another camera is already running. Stop it first.";
  return error.message;
}
