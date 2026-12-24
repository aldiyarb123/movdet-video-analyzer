// Shared header with the main navigation (DIP-62 adds the alert log link,
// DIP-76 the label comparison, DIP-75 the search-time study, DIP-77 the error review,
// DIP-62 recent analyses).

import { openAlertLog, openComparison, openErrorReview, openRecentAnalyses, openStudy, openUpload } from "../navigation";
import { useRef } from "react";

interface AppHeaderProps {
  tag: string;
  /** DIP-75: hide navigation so a study participant cannot leave the task screen. */
  navigation?: boolean;
}

export default function AppHeader({ tag, navigation = true }: AppHeaderProps) {
  const toolsRef = useRef<HTMLDetailsElement>(null);
  function useTool(navigate: () => void) {
    if (toolsRef.current) toolsRef.current.open = false;
    navigate();
  }

  if (!navigation) {
    return (
      <header className="header">
        <div className="logo">▣ MotionScope</div>
        <nav className="headerNav" aria-label="Main">
          <span className="headerTag">{tag}</span>
        </nav>
      </header>
    );
  }
  return (
    <header className="header">
      <div className="logo">▣ MotionScope</div>
      <nav className="headerNav" aria-label="Main">
        <button type="button" className="headerLink" onClick={openUpload}>
          New analysis
        </button>
        <button
          type="button"
          className="headerLink"
          onClick={openRecentAnalyses}
          title="Processed videos: open the result of an earlier analysis"
        >
          Recent analyses
        </button>
        <details ref={toolsRef} className="headerTools">
          <summary className="headerLink">Tools</summary>
          <div className="headerToolsList">
            <button type="button" className="headerLink" onClick={() => useTool(openAlertLog)}>Alert log</button>
            <button type="button" className="headerLink" onClick={() => useTool(openComparison)}>Compare labels</button>
            <button type="button" className="headerLink" onClick={() => useTool(openErrorReview)}>Model errors</button>
            <button type="button" className="headerLink" onClick={() => useTool(openStudy)}>Search study</button>
          </div>
        </details>
      </nav>
    </header>
  );
}
