import { describe, expect, it } from "vitest";
import { frameToSeconds, secondsToFrame } from "../api/aa/time";
import type { Track } from "../api/jobs";
import {
  buildFrameIndex,
  containRect,
  frameAtTime,
  sourceBoxToDisplay,
  sourcePointToDisplay,
  sourceXyxyToDisplay,
  timeForFrame,
} from "./overlayGeometry";

describe("containRect", () => {
  it("letterboxes a wide video in a taller container (bars top and bottom)", () => {
    expect(containRect(800, 600, 1920, 1080)).toEqual({ x: 0, y: 75, width: 800, height: 450 });
  });

  it("pillarboxes a narrow video in a wider container (bars left and right)", () => {
    expect(containRect(1000, 450, 1920, 1080)).toEqual({ x: 100, y: 0, width: 800, height: 450 });
  });

  it("returns an empty rect for unknown sizes", () => {
    expect(containRect(800, 600, 0, 0)).toEqual({ x: 0, y: 0, width: 0, height: 0 });
  });
});

describe("sourceBoxToDisplay", () => {
  it("maps original-frame pixels into the letterboxed content rect", () => {
    const content = containRect(800, 600, 1920, 1080); // scale 800/1920, y offset 75
    const box = sourceBoxToDisplay({ x: 960, y: 540, width: 192, height: 108 }, 1920, 1080, content);
    expect(box.x).toBeCloseTo(400);
    expect(box.y).toBeCloseTo(75 + 225);
    expect(box.width).toBeCloseTo(80);
    expect(box.height).toBeCloseTo(45);
  });

  it("keeps the same relative position after resizing the player", () => {
    const small = sourceBoxToDisplay({ x: 100, y: 50, width: 40, height: 20 }, 640, 360, containRect(320, 240, 640, 360));
    const large = sourceBoxToDisplay({ x: 100, y: 50, width: 40, height: 20 }, 640, 360, containRect(1280, 960, 640, 360));
    expect(large.width / small.width).toBeCloseTo(4);
    expect((large.x - 0) / (small.x - 0)).toBeCloseTo(4);
  });
});

describe("frameAtTime / timeForFrame", () => {
  it("tolerates floating point error at frame boundaries", () => {
    expect(frameAtTime(1 / 30, 30, 100)).toBe(1);
    expect(frameAtTime(0.033333, 30, 100)).toBe(1);
  });

  it("clamps to the last frame and handles missing fps", () => {
    expect(frameAtTime(100, 25, 50)).toBe(49);
    expect(frameAtTime(1, 0, 50)).toBe(0);
    expect(frameAtTime(-1, 25, 50)).toBe(0);
  });

  it("round-trips a frame through its seek time", () => {
    for (const fps of [24, 25, 29.97, 30, 60]) {
      for (const frame of [0, 1, 17, 299]) {
        expect(frameAtTime(timeForFrame(frame, fps), fps, 1000)).toBe(frame);
      }
    }
  });
});

// DIP-76: the whole chain the annotation screen relies on, for every frame of
// long recordings: seek to frame k -> presented frame -> stored seconds -> frame k.
describe("frame accuracy across common frame rates (DIP-76)", () => {
  const RATES = [24, 25, 30000 / 1001, 30, 60000 / 1001, 60];
  const FRAMES = 100_000;

  it("a seek to frame k reports frame k", () => {
    for (const fps of RATES) {
      for (let frame = 0; frame < FRAMES; frame++) {
        if (frameAtTime(timeForFrame(frame, fps), fps, FRAMES) !== frame) {
          throw new Error(`fps ${fps}: seek to ${frame} reported ${frameAtTime(timeForFrame(frame, fps), fps, FRAMES)}`);
        }
      }
    }
  });

  it("a presented frame time (exact, or a few microseconds early) maps to its frame", () => {
    for (const fps of RATES) {
      for (let frame = 0; frame < FRAMES; frame++) {
        for (const time of [frame / fps, frame / fps - 1e-6]) {
          if (frameAtTime(time, fps, FRAMES) !== frame) {
            throw new Error(`fps ${fps}: media time ${time} reported ${frameAtTime(time, fps, FRAMES)}, expected ${frame}`);
          }
        }
      }
    }
  });

  it("maps presentation times stored with millisecond precision (MKV/WebM timebase) to their frame", () => {
    for (const fps of RATES) {
      for (let frame = 0; frame < FRAMES; frame++) {
        const time = Math.round((frame / fps) * 1000) / 1000;
        if (frameAtTime(time, fps, FRAMES) !== frame) {
          throw new Error(`fps ${fps}: ms timestamp ${time} reported ${frameAtTime(time, fps, FRAMES)}, expected ${frame}`);
        }
      }
    }
  });

  it("stored annotation seconds return the marked frame", () => {
    for (const fps of RATES) {
      for (let frame = 0; frame < FRAMES; frame++) {
        if (secondsToFrame(frameToSeconds(frame, fps), fps) !== frame) {
          throw new Error(`fps ${fps}: frame ${frame} stored as ${frameToSeconds(frame, fps)} s`);
        }
        // The stored value also opens the same frame when used as a media time (e.g. a "t=" link).
        if (frameAtTime(frameToSeconds(frame, fps), fps, FRAMES) !== frame) {
          throw new Error(`fps ${fps}: stored ${frameToSeconds(frame, fps)} s shows frame ${frameAtTime(frameToSeconds(frame, fps), fps, FRAMES)}`);
        }
      }
    }
  });
});

describe("buildFrameIndex", () => {
  it("indexes sparse boxes by frame number, not by array position", () => {
    const track: Track = {
      id: 7, class: "person", first_frame: 10, last_frame: 30, moving: true, displacement_px: 50,
      boxes: [[10, 1, 2, 3, 4], [30, 5, 6, 7, 8]],
    };
    const index = buildFrameIndex([track]);
    expect(index.get(0)).toBeUndefined();
    expect(index.get(1)).toBeUndefined();
    expect(index.get(10)?.[0]).toMatchObject({ x: 1, y: 2, width: 3, height: 4 });
    expect(index.get(30)?.[0]).toMatchObject({ x: 5, y: 6, width: 7, height: 8 });
  });
});

describe("live camera geometry", () => {
  it("maps xyxy boxes from the original frame through a downscaled, letterboxed preview", () => {
    // 1280x720 source, 960x540 preview JPEG, shown in a 800x600 stage (letterbox y = 75).
    const content = containRect(800, 600, 960, 540);
    const box = sourceXyxyToDisplay([640, 360, 1280, 720], 1280, 720, content);
    expect(box.x).toBeCloseTo(400);
    expect(box.y).toBeCloseTo(75 + 225);
    expect(box.width).toBeCloseTo(400);
    expect(box.height).toBeCloseTo(225);
    const point = sourcePointToDisplay(1280, 0, 1280, 720, content);
    expect(point).toEqual({ x: 800, y: 75 });
  });

  it("does not depend on the preview size, only on its aspect", () => {
    const fromSmall = sourceXyxyToDisplay([100, 100, 200, 200], 1280, 720, containRect(800, 600, 640, 360));
    const fromLarge = sourceXyxyToDisplay([100, 100, 200, 200], 1280, 720, containRect(800, 600, 1280, 720));
    expect(fromSmall).toEqual(fromLarge);
  });
});
