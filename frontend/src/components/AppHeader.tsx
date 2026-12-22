// Shared header with the main navigation (DIP-62 adds the alert log link,
// DIP-76 the label comparison).

import { openAlertLog, openComparison, openUpload } from "../navigation";

interface AppHeaderProps {
  tag: string;
}

export default function AppHeader({ tag }: AppHeaderProps) {
  return (
    <header className="header">
      <div className="logo">▣ MotionScope</div>
      <nav className="headerNav" aria-label="Main">
        <button type="button" className="headerLink" onClick={openUpload}>
          New analysis
        </button>
        <button type="button" className="headerLink" onClick={() => openAlertLog()}>
          Alert log
        </button>
        <button type="button" className="headerLink" onClick={() => openComparison()}>
          Compare labels
        </button>
        <span className="headerTag">{tag}</span>
      </nav>
    </header>
  );
}
