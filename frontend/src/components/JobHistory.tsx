// Recent jobs (GET /api/jobs) so an older result can be reopened.

import { useEffect, useState } from "react";
import { ApiError, listJobs, type Job } from "../api/jobs";

interface JobHistoryProps {
  lastJobId: string | null;
  onOpen: (jobId: string) => void;
}

const MAX_ROWS = 10;

export default function JobHistory({ lastJobId, onOpen }: JobHistoryProps) {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    listJobs().then(
      (data) => active && setJobs(data),
      (err: unknown) => active && setError(err instanceof ApiError ? err.message : "Cannot load jobs.")
    );
    return () => {
      active = false;
    };
  }, [attempt]);

  function retry() {
    setError("");
    setJobs(null);
    setAttempt((value) => value + 1);
  }

  return (
    <section className="card historyCard">
      <div className="historyHeading">
        <h2>Recent Jobs</h2>
        <button type="button" className="linkButton" onClick={retry}>
          Refresh
        </button>
      </div>

      {lastJobId && (
        <p className="hint">
          Last opened job: <code>{lastJobId}</code>{" "}
          <button type="button" className="linkButton" onClick={() => onOpen(lastJobId)}>
            Continue →
          </button>
        </p>
      )}

      {error && <p className="errorText">{error}</p>}
      {!error && jobs === null && <p className="hint">Loading jobs…</p>}
      {jobs?.length === 0 && <p className="hint">No jobs yet.</p>}

      {jobs && jobs.length > 0 && (
        <table className="historyTable">
          <thead>
            <tr>
              <th>Created</th>
              <th>File</th>
              <th>Status</th>
              <th>Tracks</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {jobs.slice(0, MAX_ROWS).map((job) => (
              <tr key={job.id} className={job.id === lastJobId ? "lastJob" : undefined}>
                <td>{new Date(job.created_at).toLocaleString()}</td>
                <td className="fileCell">{job.filename}</td>
                <td>{job.status}</td>
                <td>{job.summary ? job.summary.tracks_total : "—"}</td>
                <td>
                  <button type="button" className="linkButton" onClick={() => onOpen(job.id)}>
                    Open
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
