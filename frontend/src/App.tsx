
import { useEffect, useMemo, useState } from "react";
import {
  buildAnalysisSettings,
  checkForecastForm,
  describeForecastError,
  loadAnalysisBase,
  loadForecastForm,
  loadForecastSource,
  reuseSettings,
  saveAnalysisBase,
  saveForecastForm,
  saveForecastSource,
  type ForecastForm,
  type ForecastSource,
} from "./api/aa/forecastSettings";
import { listAnticipationModels, type ModelsResponse } from "./api/aa/models";
import {
  TERMINAL_CAMERA_STATES,
  listCameraSources,
  listCameras,
  startCamera,
  type CameraSourceInfo,
} from "./api/cameras";
import { createJob, getHealth, type AnalysisSettings, type AnalysisSettingsInput, type InferenceDevice, type TargetClass } from "./api/jobs";
import AlertDetail from "./components/alerts/AlertDetail";
import AlertLog from "./components/alerts/AlertLog";
import AppHeader from "./components/AppHeader";
import CameraSessionCard from "./components/CameraSessionCard";
import JobHistory from "./components/JobHistory";
import ResultsViewer from "./components/ResultsViewer";
import AnnotationScreen from "./components/aa/AnnotationScreen";
import ErrorReviewScreen from "./components/aa/ErrorReviewScreen";
import ForecastSettingsPanel from "./components/aa/ForecastSettingsPanel";
import LabelComparisonScreen from "./components/aa/LabelComparisonScreen";
import LiveCameraView from "./components/live/LiveCameraView";
import SearchStudyScreen from "./components/study/SearchStudyScreen";
import {
  openAnnotation,
  openComparison,
  openJob,
  openLiveCamera,
  openUpload,
  readLastJob,
  rememberLastJob,
  useRoute,
} from "./navigation";
import "./App.css";

// laptop/backpack/suitcase: target objects of action anticipation (DIP-47, DIP-50).
const objectClasses = ["person", "car", "bicycle", "truck", "bus", "laptop", "backpack", "suitcase"];
const identityClasses: TargetClass[] = ["laptop", "backpack", "suitcase"];

const savedBase = loadAnalysisBase();

function App() {
  const [video, setVideo] = useState<File | null>(null);
  const [classes, setClasses] = useState<string[]>(savedBase?.classes ?? ["person", "car"]);
  const [confidence, setConfidence] = useState(savedBase?.confidence ?? 0.35);
  const [motionThreshold, setMotionThreshold] = useState(savedBase?.motion.min_displacement_px ?? 25);
  const [tracker, setTracker] = useState<AnalysisSettings["tracker"]>(savedBase?.tracker ?? "bytetrack");
  const [singleObjectClass, setSingleObjectClass] = useState<TargetClass | "">("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // DIP-55: source and forecast mode, restored per source from this browser.
  const [source, setSource] = useState<ForecastSource>(loadForecastSource);
  const [forms, setForms] = useState<Record<ForecastSource, ForecastForm>>(() => ({
    file: loadForecastForm("file"),
    camera: loadForecastForm("camera"),
  }));
  const [models, setModels] = useState<ModelsResponse | null>(null);
  const [modelsError, setModelsError] = useState("");
  const [processor, setProcessor] = useState<string | null>(null);
  const [cameraSources, setCameraSources] = useState<CameraSourceInfo[] | null>(null);
  const [cameraSourcesError, setCameraSourcesError] = useState("");
  const [cameraSourceId, setCameraSourceId] = useState("");
  const [visionDevice, setVisionDevice] = useState<InferenceDevice>("cpu");
  const [cameraId, setCameraId] = useState<string | null>(null);
  const form = forms[source];

  // DIP-48: "#/jobs/<id>" opens a job; the hash survives page reloads.
  const route = useRoute();
  const routeJobId = route.page === "job" || route.page === "annotate" ? route.jobId : null;

  useEffect(() => {
    if (routeJobId) rememberLastJob(routeJobId);
  }, [routeJobId]);

  const onUploadPage = route.page === "upload";

  // Backend capabilities for the forecast form; failures are shown, not hidden.
  useEffect(() => {
    if (!onUploadPage) return;
    let active = true;
    listAnticipationModels().then(
      (data) => {
        if (!active) return;
        setModels(data);
        setModelsError("");
      },
      (err: unknown) => active && setModelsError(err instanceof Error ? err.message : "Model list unavailable.")
    );
    getHealth().then(
      (health) => active && setProcessor(health.processor),
      () => active && setProcessor(null)
    );
    listCameraSources().then(
      (list) => {
        if (!active) return;
        setCameraSources(list);
        setCameraSourceId((current) => (list.some((s) => s.id === current) ? current : (list[0]?.id ?? "")));
      },
      (err: unknown) => active && setCameraSourcesError(err instanceof Error ? err.message : "Camera sources unavailable.")
    );
    // Reattach to a camera that is still running after a page reload.
    listCameras().then(
      (sessions) => {
        const running = sessions.find((session) => !TERMINAL_CAMERA_STATES.includes(session.status));
        if (active && running) setCameraId(running.id);
      },
      () => undefined
    );
    return () => {
      active = false;
    };
  }, [onUploadPage]);

  const check = useMemo(
    () => checkForecastForm(form, { source, processor, models }),
    [form, source, processor, models]
  );

  function chooseSource(next: ForecastSource) {
    setSource(next);
    saveForecastSource(next);
    setError("");
  }

  function updateForm(next: ForecastForm) {
    setForms((current) => ({ ...current, [source]: next }));
    saveForecastForm(source, next);
  }

  function applyJobSettings(settings: AnalysisSettings) {
    reuseSettings(settings);
    setClasses([...settings.classes]);
    setConfidence(settings.confidence);
    setTracker(settings.tracker);
    setMotionThreshold(settings.motion.min_displacement_px);
    setForms((current) => ({ ...current, file: loadForecastForm("file") }));
    setSource("file");
    setVideo(null);
    setSingleObjectClass(settings.single_object_class ?? "");
    openUpload();
  }

  function baseSettings(): AnalysisSettingsInput {
    return {
      classes,
      confidence,
      tracker,
      motion: { min_displacement_px: motionThreshold, window_frames: 15 },
    };
  }

  function handleFile(file?: File) {
    setError("");

    if (!file) return;

    const extension = file.name.split(".").pop()?.toLowerCase();

    if (!["mp4", "avi", "mov", "mkv"].includes(extension ?? "")) {
      setError("Unsupported video format. Use MP4, AVI, MOV or MKV.");
      setVideo(null);
      return;
    }

    if (file.size > 500 * 1024 * 1024) {
      setError("File must be smaller than 500 MB.");
      setVideo(null);
      return;
    }

    setVideo(file);
  }

  function toggleClass(className: string) {
    setClasses((current) =>
      current.includes(className)
        ? current.filter((item) => item !== className)
        : [...current, className]
    );
  }

  async function handleSubmit(
    event: React.SubmitEvent<HTMLFormElement>
  ) {
    event.preventDefault();

    if (classes.length === 0 || loading || check.errors.length > 0) return;
    if (source === "file" && !video) return;
    if (source === "camera" && !cameraSourceId) return;

    const base = baseSettings();
    const settings = buildAnalysisSettings(base, form);
    if (source === "file" && singleObjectClass && classes.includes(singleObjectClass)) {
      settings.single_object_class = singleObjectClass;
    }
    saveAnalysisBase(base);

    setLoading(true);
    setError("");

    try {
      if (source === "file" && video) {
        const job = await createJob(video, settings);
        openJob(job.id);
      } else {
        const camera = await startCamera({ source_id: cameraSourceId, settings, device: visionDevice });
        setCameraId(camera.id);
        openLiveCamera(camera.id);
      }
    } catch (err) {
      setError(describeForecastError(err, source));
    } finally {
      setLoading(false);
    }
  }

  const noCameraSource = source === "camera" && (cameraSources?.length === 0 || !cameraSourceId);
  const submitDisabled =
    classes.length === 0 ||
    loading ||
    check.errors.length > 0 ||
    (source === "file" ? !video : noCameraSource || cameraId !== null);

  // DIP-48: Results of one job
  if (route.page === "job") {
    return (
      <div className="app">
        <AppHeader tag="Results Viewer · DIP-48" />

        <main className="container">
          <ResultsViewer
            key={`${route.jobId}@${route.startTimeS ?? ""}`}
            jobId={route.jobId}
            startTimeS={route.startTimeS}
            onBack={openUpload}
            onAnnotate={() => openAnnotation(route.jobId)}
            onReuseSettings={applyJobSettings}
          />
        </main>
      </div>
    );
  }

  // DIP-50: Temporal interaction annotation of one job
  if (route.page === "annotate") {
    return (
      <div className="app">
        <AppHeader tag="Annotation · DIP-50" />

        <main className="container wideContainer">
          <AnnotationScreen
            key={route.jobId}
            jobId={route.jobId}
            onBack={() => openJob(route.jobId)}
            onCompare={() => openComparison(route.jobId)}
          />
        </main>
      </div>
    );
  }

  // DIP-76: Comparison of two independent label files
  if (route.page === "compare") {
    const { jobId } = route;
    return (
      <div className="app">
        <AppHeader tag="Label Comparison · DIP-76" />

        <main className="container wideContainer">
          <LabelComparisonScreen
            key={jobId ?? ""}
            jobId={jobId}
            onBack={jobId ? () => openAnnotation(jobId) : null}
          />
        </main>
      </div>
    );
  }

  // DIP-77: Missed events and false alerts from an imported error file
  if (route.page === "errors") {
    return (
      <div className="app">
        <AppHeader tag="Model Errors · DIP-77" />

        <main className="container wideContainer">
          <ErrorReviewScreen />
        </main>
      </div>
    );
  }

  // DIP-59: Live camera view of a started session
  if (route.page === "camera") {
    return (
      <div className="app">
        <AppHeader tag="Live Camera · DIP-59" />

        <main className="container wideContainer">
          <LiveCameraView
            key={route.cameraId}
            cameraId={route.cameraId}
            onBack={openUpload}
            onOpenCamera={openLiveCamera}
          />
        </main>
      </div>
    );
  }

  // DIP-75: Search-time study (no navigation while participants work)
  if (route.page === "study") {
    return (
      <div className="app">
        <AppHeader tag="Search-time study · DIP-75" navigation={false} />

        <main className="container wideContainer">
          <SearchStudyScreen />
        </main>
      </div>
    );
  }

  // DIP-62: Alert log and alert detail
  if (route.page === "alerts" || route.page === "alert") {
    return (
      <div className="app">
        <AppHeader tag="Alert Log · DIP-62" />

        <main className="container wideContainer">
          {route.page === "alerts" ? (
            <AlertLog key={route.query} query={route.query} />
          ) : (
            <AlertDetail key={route.alertId} alertId={route.alertId} query={route.query} />
          )}
        </main>
      </div>
    );
  }

  // DIP-17: Existing upload screen
  return (
    <div className="app">
      <AppHeader tag="Frontend + API Client · DIP-17" />

      <main className="container">
        <h1>New Analysis</h1>

        <p className="subtitle">
          Upload a video, configure detection settings and
          create an analysis job.
        </p>

        <form onSubmit={handleSubmit} className="layout">
          <section className="card">
            <h2>1. Source</h2>

            <div className="sourceTabs" role="tablist">
              {(["file", "camera"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  role="tab"
                  aria-selected={source === value}
                  className={source === value ? "sourceTab active" : "sourceTab"}
                  onClick={() => chooseSource(value)}
                >
                  {value === "file" ? "Video file" : "Camera"}
                </button>
              ))}
            </div>

            {source === "camera" ? (
              <div className="cameraSource">
                {cameraSourcesError && <p className="errorText">Camera sources unavailable: {cameraSourcesError}</p>}
                {cameraSources?.length === 0 && (
                  <p className="errorText">No camera sources are configured on the server.</p>
                )}
                {cameraSources && cameraSources.length > 0 && (
                  <>
                    <label className="fieldLabel" htmlFor="cameraSource">Camera source</label>
                    <select id="cameraSource" value={cameraSourceId} onChange={(event) => setCameraSourceId(event.target.value)}>
                      {cameraSources.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.label} ({item.kind}, {item.id})
                        </option>
                      ))}
                    </select>
                  </>
                )}
                <label className="fieldLabel" htmlFor="visionDevice">Vision device (YOLO)</label>
                <select id="visionDevice" value={visionDevice} onChange={(event) => setVisionDevice(event.target.value as InferenceDevice)}>
                  <option value="cpu">cpu</option>
                  <option value="mps">mps</option>
                  <option value="cuda:0">cuda:0</option>
                </select>
              </div>
            ) : (
            <>
            <label
              className="uploadArea"
              htmlFor="videoUpload"
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => {
                event.preventDefault();
                handleFile(event.dataTransfer.files[0]);
              }}
            >
              <span className="uploadIcon">↑</span>

              <strong>
                {video
                  ? video.name
                  : "Choose a video or drag it here"}
              </strong>

              <span>
                MP4, AVI, MOV, MKV · Maximum 500 MB
              </span>

              {video && (
                <span className="fileSize">
                  {(video.size / (1024 * 1024)).toFixed(2)}
                  {" "}MB selected
                </span>
              )}
            </label>

            <input
              id="videoUpload"
              className="hiddenInput"
              type="file"
              accept=".mp4,.avi,.mov,.mkv"
              onChange={(event) =>
                handleFile(event.target.files?.[0])
              }
            />

            </>
            )}
          </section>

          <section className="card">
            <h2>Choose what to detect</h2>

            <label className="fieldLabel">
              Objects
            </label>

            <div className="chips">
              {objectClasses.map((className) => (
                <button
                  type="button"
                  key={className}
                  className={
                    classes.includes(className)
                      ? "chip active"
                      : "chip"
                  }
                  aria-pressed={classes.includes(className)}
                  onClick={() => toggleClass(className)}
                >
                  {className}
                </button>
              ))}
            </div>

            {classes.length === 0 && (
              <p className="hint errorText">
                Select at least one object class.
              </p>
            )}

            {source === "file" && identityClasses.some((name) => classes.includes(name)) && (
              <label className="fieldLabel" htmlFor="single-object">
                Keep one object name across the video
                <select id="single-object"
                  value={classes.includes(singleObjectClass) ? singleObjectClass : ""}
                  onChange={(event) => setSingleObjectClass(event.target.value as TargetClass | "")}>
                  <option value="">Track items separately</option>
                  {identityClasses.filter((name) => classes.includes(name)).map((name) => (
                    <option key={name} value={name}>
                      {name === "laptop" ? "The only laptop is Laptop 1" : `The only bag is a ${name}`}
                    </option>
                  ))}
                </select>
              </label>
            )}

            <details className="reviewDetails uploadAdvanced" open={check.errors.length > 0 || undefined}>
              <summary>Advanced settings</summary>
            <label
              className="fieldLabel"
              htmlFor="confidence"
            >
              Confidence Threshold: {confidence.toFixed(2)}
            </label>

            <input
              id="confidence"
              type="range"
              min="0.1"
              max="0.9"
              step="0.05"
              value={confidence}
              onChange={(event) =>
                setConfidence(Number(event.target.value))
              }
            />

            <div className="rangeHints">
              <span>More detections</span>
              <span>Higher confidence</span>
            </div>

            <label
              className="fieldLabel"
              htmlFor="motion"
            >
              Moving Threshold: {motionThreshold} px
            </label>

            <input
              id="motion"
              type="range"
              min="5"
              max="100"
              step="5"
              value={motionThreshold}
              onChange={(event) =>
                setMotionThreshold(Number(event.target.value))
              }
            />

            <label
              className="fieldLabel"
              htmlFor="tracker"
            >
              Tracker
            </label>

            <select
              id="tracker"
              value={tracker}
              onChange={(event) =>
                setTracker(event.target.value as AnalysisSettings["tracker"])
              }
            >
              <option value="bytetrack">
                ByteTrack (recommended)
              </option>

              <option value="botsort">
                BoT-SORT
              </option>
            </select>

            <ForecastSettingsPanel
              source={source}
              form={form}
              onChange={updateForm}
              models={models}
              modelsError={modelsError}
              check={check}
              classes={classes}
            />
            </details>

            <button
              type="submit"
              className="primaryButton"
              disabled={submitDisabled}
            >
              {loading
                ? "Starting…"
                : source === "camera"
                  ? "Start Camera"
                  : "Start Analysis"}
            </button>
            {source === "camera" && cameraId && (
              <p className="hint">A camera session is open below; stop and close it to start another.</p>
            )}
          </section>
        </form>

        {cameraId && (
          <CameraSessionCard
            key={cameraId}
            cameraId={cameraId}
            onClose={() => setCameraId(null)}
            onOpenLive={() => openLiveCamera(cameraId)}
          />
        )}

        {error && (
          <div
            className="message errorMessage"
            role="alert"
          >
            <strong>Request failed</strong>
            <p>{error}</p>
          </div>
        )}

        <JobHistory lastJobId={readLastJob()} onOpen={openJob} focus={route.page === "upload" && route.recent === true} />

        <p className="footerNote">
          MotionScope Diploma Project · Frontend
          Skeleton & Results Viewer
        </p>
      </main>
    </div>
  );
}

export default App;
