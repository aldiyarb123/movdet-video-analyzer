
import { useEffect, useState } from "react";
import { createJob, type AnalysisSettings } from "./api/jobs";
import JobHistory from "./components/JobHistory";
import ResultsViewer from "./components/ResultsViewer";
import AnnotationScreen from "./components/aa/AnnotationScreen";
import { openAnnotation, openJob, openUpload, readLastJob, rememberLastJob, useRoute } from "./navigation";
import "./App.css";

// laptop/backpack/suitcase: target objects of action anticipation (DIP-47, DIP-50).
const objectClasses = ["person", "car", "bicycle", "truck", "bus", "laptop", "backpack", "suitcase"];

function App() {
  const [video, setVideo] = useState<File | null>(null);
  const [classes, setClasses] = useState<string[]>(["person", "car"]);
  const [confidence, setConfidence] = useState(0.35);
  const [motionThreshold, setMotionThreshold] = useState(25);
  const [tracker, setTracker] = useState<AnalysisSettings["tracker"]>("bytetrack");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // DIP-48: "#/jobs/<id>" opens a job; the hash survives page reloads.
  const route = useRoute();
  const routeJobId = route.page === "upload" ? null : route.jobId;

  useEffect(() => {
    if (routeJobId) rememberLastJob(routeJobId);
  }, [routeJobId]);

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

    if (!video || classes.length === 0 || loading) return;

    const settings: AnalysisSettings = {
      classes,
      confidence,
      tracker,
      motion: {
        min_displacement_px: motionThreshold,
        window_frames: 15,
      },
    };

    setLoading(true);
    setError("");

    try {
      const job = await createJob(video, settings);
      openJob(job.id);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "An unexpected error occurred."
      );
    } finally {
      setLoading(false);
    }
  }

  // DIP-48: Results of one job
  if (route.page === "job") {
    return (
      <div className="app">
        <header className="header">
          <div className="logo">▣ MotionScope</div>
          <span className="headerTag">
            Results Viewer · DIP-48
          </span>
        </header>

        <main className="container">
          <ResultsViewer
            key={route.jobId}
            jobId={route.jobId}
            onBack={openUpload}
            onAnnotate={() => openAnnotation(route.jobId)}
          />
        </main>
      </div>
    );
  }

  // DIP-50: Temporal interaction annotation of one job
  if (route.page === "annotate") {
    return (
      <div className="app">
        <header className="header">
          <div className="logo">▣ MotionScope</div>
          <span className="headerTag">
            Annotation · DIP-50
          </span>
        </header>

        <main className="container wideContainer">
          <AnnotationScreen
            key={route.jobId}
            jobId={route.jobId}
            onBack={() => openJob(route.jobId)}
          />
        </main>
      </div>
    );
  }

  // DIP-17: Existing upload screen
  return (
    <div className="app">
      <header className="header">
        <div className="logo">▣ MotionScope</div>
        <span className="headerTag">
          Frontend + API Client · DIP-17
        </span>
      </header>

      <main className="container">
        <h1>New Analysis</h1>

        <p className="subtitle">
          Upload a video, configure detection settings and
          create an analysis job.
        </p>

        <form onSubmit={handleSubmit} className="layout">
          <section className="card">
            <h2>1. Upload Video</h2>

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

            <div className="infoBox">
              <strong>How it works</strong>

              <p>
                This frontend sends the video and
                configuration to the FastAPI endpoint{" "}
                <code>POST /api/jobs</code>.
              </p>

              <p>
                Actual video processing requires
                the backend service.
              </p>
            </div>
          </section>

          <section className="card">
            <h2>2. Analysis Settings</h2>

            <label className="fieldLabel">
              Object Classes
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

            <button
              type="submit"
              className="primaryButton"
              disabled={
                !video ||
                classes.length === 0 ||
                loading
              }
            >
              {loading
                ? "Sending to API..."
                : "Start Analysis"}
            </button>
          </section>
        </form>

        {error && (
          <div
            className="message errorMessage"
            role="alert"
          >
            <strong>Request failed</strong>
            <p>{error}</p>
          </div>
        )}

        <JobHistory lastJobId={readLastJob()} onOpen={openJob} />

        <p className="footerNote">
          MotionScope Diploma Project · Frontend
          Skeleton & Results Viewer
        </p>
      </main>
    </div>
  );
}

export default App;
