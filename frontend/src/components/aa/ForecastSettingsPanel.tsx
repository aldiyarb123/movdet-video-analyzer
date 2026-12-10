// DIP-55: forecast mode settings (features + GRU anticipation) for a file job or a camera.

import {
  ACTIONS,
  DEVICES,
  HORIZONS,
  TARGET_CLASSES,
  availableHorizons,
  describeCode,
  requiredClasses,
  type FormCheck,
  type ForecastForm,
  type ForecastSource,
} from "../../api/aa/forecastSettings";
import type { ModelsResponse } from "../../api/aa/models";
import type { HorizonS, InferenceDevice, TargetClass } from "../../api/jobs";
import type { ForecastAction } from "../../api/aa/forecasts";

interface ForecastSettingsPanelProps {
  source: ForecastSource;
  form: ForecastForm;
  onChange: (form: ForecastForm) => void;
  models: ModelsResponse | null;
  modelsError: string;
  check: FormCheck;
  /** Detector classes chosen above, to show which ones forecasting adds. */
  classes: string[];
}

function toggle<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

export default function ForecastSettingsPanel({
  source,
  form,
  onChange,
  models,
  modelsError,
  check,
  classes,
}: ForecastSettingsPanelProps) {
  const update = (changes: Partial<ForecastForm>) => onChange({ ...form, ...changes });
  const horizons = availableHorizons(form, models);
  const added = requiredClasses(form).filter((name) => !classes.includes(name));
  const installed = models?.models ?? [];
  const modelIds = installed.map((model) => model.model_id);

  return (
    <div className="forecastPanel">
      <h3>Forecast mode</h3>
      <p className="hint">
        Off by default. Pose/interaction features (DIP-52) feed the GRU forecaster (DIP-58) for pickup and handover
        of a laptop, backpack or suitcase{source === "camera" ? " on the live camera" : ""}.
      </p>

      <label className="switchLabel">
        <input
          type="checkbox"
          checked={form.featuresEnabled}
          onChange={(event) =>
            update({
              featuresEnabled: event.target.checked,
              anticipationEnabled: event.target.checked ? form.anticipationEnabled : false,
            })
          }
        />
        Extract pose/interaction features
      </label>

      <label className="switchLabel">
        <input
          type="checkbox"
          checked={form.anticipationEnabled}
          onChange={(event) =>
            update({
              anticipationEnabled: event.target.checked,
              featuresEnabled: event.target.checked ? true : form.featuresEnabled,
            })
          }
        />
        Forecast pickup / handover (GRU)
      </label>

      {(form.featuresEnabled || form.anticipationEnabled) && (
        <>
          <span className="fieldLabel">Target objects</span>
          <div className="chips">
            <span className="chip active locked" title="Always tracked for forecasting">person</span>
            {TARGET_CLASSES.map((name) => (
              <button
                type="button"
                key={name}
                className={form.targetClasses.includes(name) ? "chip active" : "chip"}
                aria-pressed={form.targetClasses.includes(name)}
                onClick={() => update({ targetClasses: toggle<TargetClass>(form.targetClasses, name) })}
              >
                {name}
              </button>
            ))}
          </div>
          {added.length > 0 && (
            <p className="hint">Added to the detector classes for forecasting: {added.join(", ")}.</p>
          )}
        </>
      )}

      {form.anticipationEnabled && (
        <>
          <div className="forecastGrid">
            <label>
              Model
              <select value={form.modelId} onChange={(event) => update({ modelId: event.target.value })}>
                {!modelIds.includes(form.modelId) && <option value={form.modelId}>{form.modelId} (not installed)</option>}
                {installed.map((model) => (
                  <option key={model.model_id} value={model.model_id}>
                    {model.model_id}
                    {model.state === "metadata_valid" ? ` · ${model.model_version}` : ` · unavailable (${model.error_code})`}
                  </option>
                ))}
              </select>
            </label>
            <label>
              GRU device
              <select value={form.device} onChange={(event) => update({ device: event.target.value as InferenceDevice })}>
                {DEVICES.map((device) => (
                  <option key={device} value={device}>
                    {device}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {modelsError && <p className="errorText">Model list unavailable: {modelsError}</p>}
          {models?.state === "model_unavailable" && (
            <p className="hint warningText">
              No trained GRU model is installed on the server (<code>model_unavailable</code>).
            </p>
          )}
          {installed
            .filter((model) => model.state === "unavailable")
            .map((model) => (
              <p key={model.model_id} className="hint warningText">
                {model.model_id}: {model.state === "unavailable" ? describeCode(model.error_code) : ""}
              </p>
            ))}

          <span className="fieldLabel">Horizons</span>
          <div className="chips">
            {HORIZONS.map((horizon) => {
              const supported = horizons.includes(horizon);
              return (
                <label key={horizon} className={supported ? "checkChip" : "checkChip disabled"}>
                  <input
                    type="checkbox"
                    disabled={!supported && !form.horizons.includes(horizon)}
                    checked={form.horizons.includes(horizon)}
                    onChange={() => update({ horizons: toggle<HorizonS>(form.horizons, horizon) })}
                  />
                  {horizon} s{horizon === 1 ? " (primary)" : ""}
                </label>
              );
            })}
          </div>

          <span className="fieldLabel">Show actions (display filter)</span>
          <div className="chips">
            {ACTIONS.map((action) => (
              <label key={action} className="checkChip">
                <input
                  type="checkbox"
                  checked={form.displayActions.includes(action)}
                  onChange={() => update({ displayActions: toggle<ForecastAction>(form.displayActions, action) })}
                />
                {action}
              </label>
            ))}
          </div>
          <p className="hint">
            The display filter only hides results in this browser; it is not sent to the backend, which always scores
            both actions. Scores are softmax outputs (<code>softmax_score_not_verified_probability</code>), not
            calibrated probabilities.
          </p>
        </>
      )}

      {check.errors.map((message) => (
        <p key={message} className="errorText">
          {message}
        </p>
      ))}
      {check.warnings.map((message) => (
        <p key={message} className="hint warningText">
          {message}
        </p>
      ))}
    </div>
  );
}
