import { describe, expect, it } from "vitest";
import { ApiError } from "../http";
import type { AnalysisSettings, AnalysisSettingsInput } from "../jobs";
import {
  DEFAULT_FORECAST_FORM,
  availableHorizons,
  buildAnalysisSettings,
  checkForecastForm,
  describeForecastError,
  formFromSettings,
  type ForecastForm,
} from "./forecastSettings";
import type { ModelsResponse } from "./models";

const base: AnalysisSettingsInput = {
  classes: ["person", "car"],
  confidence: 0.35,
  tracker: "bytetrack",
  motion: { min_displacement_px: 25, window_frames: 15 },
};

const forecastOn: ForecastForm = {
  ...DEFAULT_FORECAST_FORM,
  featuresEnabled: true,
  anticipationEnabled: true,
  targetClasses: ["backpack", "laptop"],
  horizons: [2, 1],
};

const installed: ModelsResponse = {
  state: "available",
  models: [
    {
      model_id: "action-gru-v1",
      state: "metadata_valid",
      model_version: "v1",
      schema_version: "interaction-v1",
      horizons_s: [1],
      score_kind: "softmax_score_not_verified_probability",
    },
  ],
};
const none: ModelsResponse = { state: "model_unavailable", models: [] };

describe("buildAnalysisSettings", () => {
  it("omits features and anticipation when forecasting is off (default)", () => {
    const settings = buildAnalysisSettings(base, DEFAULT_FORECAST_FORM);
    expect(settings).toEqual(base);
    expect("features" in settings).toBe(false);
    expect("anticipation" in settings).toBe(false);
  });

  it("sends FeatureSettings/AnticipationSettings fields and adds required classes", () => {
    expect(buildAnalysisSettings(base, forecastOn)).toEqual({
      ...base,
      classes: ["person", "car", "backpack", "laptop"],
      features: { enabled: true, target_classes: ["backpack", "laptop"] },
      anticipation: { enabled: true, model_id: "action-gru-v1", device: "cpu", horizons_s: [1, 2] },
    });
  });

  it("never sends the action display filter", () => {
    const settings = buildAnalysisSettings(base, { ...forecastOn, displayActions: ["pickup"] });
    expect(JSON.stringify(settings)).not.toMatch(/pickup|handover|displayActions/);
  });

  it("supports features without anticipation", () => {
    const settings = buildAnalysisSettings(base, { ...forecastOn, anticipationEnabled: false });
    expect(settings.features).toEqual({ enabled: true, target_classes: ["backpack", "laptop"] });
    expect(settings.anticipation).toBeUndefined();
  });
});

describe("checkForecastForm", () => {
  it("accepts a horizon the installed model supports", () => {
    expect(checkForecastForm({ ...forecastOn, horizons: [1] }, { source: "file", processor: "pipeline", models: installed }))
      .toEqual({ errors: [], warnings: [] });
  });

  it("rejects horizons the model was not trained for", () => {
    const { errors } = checkForecastForm(forecastOn, { source: "file", processor: "pipeline", models: installed });
    expect(errors.join()).toMatch(/no 2 s horizon/);
    expect(availableHorizons(forecastOn, installed)).toEqual([1]);
  });

  it("warns that the backend will answer 503 when no model is installed", () => {
    const { errors, warnings } = checkForecastForm({ ...forecastOn, horizons: [1] }, { source: "file", processor: "pipeline", models: none });
    expect(errors).toEqual([]);
    expect(warnings.join()).toMatch(/503 model_not_found/);
  });

  it("rejects missing targets, empty horizons and stub processing for files", () => {
    const { errors } = checkForecastForm(
      { ...forecastOn, targetClasses: [], horizons: [] },
      { source: "file", processor: "stub", models: none }
    );
    expect(errors).toHaveLength(3);
    const camera = checkForecastForm({ ...forecastOn, horizons: [1] }, { source: "camera", processor: "stub", models: none });
    expect(camera.errors).toEqual([]);
  });

  it("requires features for anticipation and a valid model ID", () => {
    const { errors } = checkForecastForm(
      { ...forecastOn, featuresEnabled: false, modelId: "../weights" },
      { source: "camera", models: none }
    );
    expect(errors.join()).toMatch(/requires feature extraction/);
    expect(errors.join()).toMatch(/Model ID/);
  });
});

describe("formFromSettings", () => {
  it("restores the form from settings stored with a job", () => {
    const stored = {
      ...base,
      tracker: "bytetrack",
      features: { enabled: true, target_classes: ["suitcase"] },
      anticipation: { enabled: true, model_id: "m2", device: "mps", horizons_s: [0.5] },
    } as AnalysisSettings;
    expect(formFromSettings(stored, DEFAULT_FORECAST_FORM)).toMatchObject({
      featuresEnabled: true,
      anticipationEnabled: true,
      targetClasses: ["suitcase"],
      modelId: "m2",
      device: "mps",
      horizons: [0.5],
    });
  });

  it("treats a backend without DIP-52/58 settings as forecasting off", () => {
    expect(formFromSettings(base as AnalysisSettings, forecastOn)).toMatchObject({
      featuresEnabled: false,
      anticipationEnabled: false,
    });
  });
});

describe("describeForecastError", () => {
  it("explains structured 503 codes and keeps the code", () => {
    const error = new ApiError("http", "GRU model is not installed.", 503, "model_not_found");
    expect(describeForecastError(error, "file")).toMatch(/No trained GRU model.*HTTP 503, model_not_found/);
  });

  it("shows 422 details and camera conflicts", () => {
    expect(describeForecastError(new ApiError("http", "Invalid settings: x", 422), "file")).toMatch(/rejected the settings: Invalid settings/);
    expect(describeForecastError(new ApiError("http", "busy", 409), "camera")).toMatch(/Another camera/);
    expect(describeForecastError(new ApiError("http", "nope", 404), "camera")).toMatch(/not configured/);
  });
});

describe("alerts block (DIP-60)", () => {
  const alertsOn: ForecastForm = {
    ...forecastOn,
    horizons: [1],
    alerts: { ...DEFAULT_FORECAST_FORM.alerts, enabled: true, actions: ["pickup"], object_classes: ["backpack"] },
  };
  const ok = { source: "file" as const, processor: "pipeline", models: installed };

  it("is off by default and then omitted from the request", () => {
    expect(DEFAULT_FORECAST_FORM.alerts.enabled).toBe(false);
    expect("alerts" in buildAnalysisSettings(base, forecastOn)).toBe(false);
  });

  it("sends every AlertSettings field when enabled", () => {
    expect(buildAnalysisSettings(base, alertsOn).alerts).toEqual({
      enabled: true, actions: ["pickup"], object_classes: ["backpack"], min_score: 0, grouping_window_s: 1,
      save_clips: true, pre_roll_s: 3, post_roll_s: 3, max_clip_s: 20,
    });
    expect(checkForecastForm(alertsOn, ok)).toEqual({ errors: [], warnings: [] });
  });

  it("mirrors the backend validators", () => {
    const check = (alerts: Partial<ForecastForm["alerts"]>, form: Partial<ForecastForm> = {}) =>
      checkForecastForm({ ...alertsOn, ...form, alerts: { ...alertsOn.alerts, ...alerts } }, ok).errors.join(" | ");
    expect(check({}, { anticipationEnabled: false })).toMatch(/require forecasting/);
    expect(check({ actions: [] })).toMatch(/alert action/);
    expect(check({ object_classes: [] })).toMatch(/object class/);
    expect(check({ min_score: 1.2 })).toMatch(/Minimum score must be between 0 and 1/);
    expect(check({ grouping_window_s: 0 })).toMatch(/Grouping window/);
    expect(check({ max_clip_s: 31 })).toMatch(/Maximum clip length must be between 1 and 30/);
    expect(check({ pre_roll_s: 10, post_roll_s: 10, max_clip_s: 15 })).toMatch(/cover pre-roll \+ post-roll/);
    expect(check({ save_clips: false, pre_roll_s: 10, post_roll_s: 10, max_clip_s: 15 })).toMatch(/cover pre-roll/);
  });

  it("warns when an alert object is not a forecast target", () => {
    const { warnings } = checkForecastForm({ ...alertsOn, targetClasses: ["laptop"] }, ok);
    expect(warnings.join()).toMatch(/not among the forecast targets: backpack/);
  });

  it("restores the alerts block from settings stored with a job", () => {
    const stored = { ...base, alerts: { ...alertsOn.alerts, min_score: 0.4 } } as AnalysisSettings;
    expect(formFromSettings(stored, DEFAULT_FORECAST_FORM).alerts).toMatchObject({ enabled: true, min_score: 0.4, actions: ["pickup"] });
    expect(formFromSettings(base as AnalysisSettings, alertsOn).alerts.enabled).toBe(false);
  });
});
