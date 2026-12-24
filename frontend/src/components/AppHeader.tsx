// Shared header with the main navigation (DIP-62 adds the alert log link,
// DIP-76 the label comparison, DIP-75 the search-time study, DIP-77 the error review,
// DIP-62 recent analyses).

import { openAlertLog, openComparison, openErrorReview, openRecentAnalyses, openStudy, openUpload } from "../navigation";

interface AppHeaderProps {
  tag: string;
  /** DIP-75: hide navigation so a study participant cannot leave the task screen. */
  navigation?: boolean;
}

export default function AppHeader({ tag, navigation = true }: AppHeaderProps) {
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
        <button type="button" className="headerLink" onClick={() => openAlertLog()}>
          Alert log
        </button>
        <button type="button" className="headerLink" onClick={() => openComparison()}>
          Compare labels
        </button>
        <button type="button" className="headerLink" onClick={openErrorReview}>
          Model errors
        </button>
        <button type="button" className="headerLink" onClick={openStudy}>
          Search study
        </button>
        <span className="headerTag">{tag}</span>
      </nav>
    </header>
  );
}
