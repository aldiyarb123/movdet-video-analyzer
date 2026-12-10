import { describe, expect, it } from "vitest";
import {
  ackFor,
  activeStreamCount,
  openCameraStream,
  streamUrl,
  type CameraFrameMessage,
  type DecodedImage,
  type SocketState,
  type StreamDeps,
  type WebSocketLike,
} from "./cameraStream";

class FakeSocket implements WebSocketLike {
  readyState = 0;
  sent: string[] = [];
  closedWith: number | null = null;
  onopen: ((event: unknown) => void) | null = null;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onclose: ((event: { code: number; reason: string }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  readonly url: string;
  constructor(url: string) {
    this.url = url;
  }
  open() {
    this.readyState = 1;
    this.onopen?.({});
  }
  receive(message: unknown) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
  serverClose(code: number, reason = "") {
    this.readyState = 3;
    this.onclose?.({ code, reason });
  }
  send(data: string) {
    this.sent.push(data);
  }
  close(code = 1000) {
    this.readyState = 3;
    this.closedWith = code;
  }
}

function frame(overrides: Partial<CameraFrameMessage> = {}): CameraFrameMessage {
  return {
    type: "frame", camera_id: "cam1", camera_source_id: "webcam-0", source_id: "cam1/connection-1",
    connection_id: 1, sequence: 17, frame_id: 43, timestamp_s: 4.3, timestamp_source: "capture_monotonic",
    captured_at: "2026-12-10T10:00:00+00:00", published_at: "2026-12-10T10:00:00.050000+00:00",
    width: 1280, height: 720, preview_width: 960, preview_height: 540, jpeg_base64: "", image_format: "jpeg",
    detections: [], poses: [], interactions: [], data_quality: [], feature_sampled: false, forecasts: [],
    anticipation: { state: "disabled" }, delivery_skipped: 0, fresh_for_ms: 600, metrics: {},
    latency_origin: "opencv_read_return", sensor_timestamp_available: false,
    ...overrides,
  };
}

function setup() {
  const sockets: FakeSocket[] = [];
  const timers: Array<() => void> = [];
  const images: Array<{ closed: boolean }> = [];
  let resolveDecode: ((image: DecodedImage) => void) | null = null;
  const deps: StreamDeps = {
    createSocket: (url) => {
      const socket = new FakeSocket(url);
      sockets.push(socket);
      return socket;
    },
    decode: () =>
      new Promise<DecodedImage>((resolve) => {
        resolveDecode = resolve;
      }),
    schedule: (callback) => {
      timers.push(callback);
      return timers.length;
    },
    cancel: () => undefined,
  };
  const decodeNow = async () => {
    const image = { width: 960, height: 540, closed: false, close() { this.closed = true; } };
    images.push(image);
    resolveDecode?.(image);
    resolveDecode = null;
    await new Promise((r) => setTimeout(r, 0));
  };
  return { sockets, timers, images, deps, decodeNow };
}

describe("camera stream client", () => {
  it("builds the stream URL from the page location", () => {
    expect(streamUrl("cam 1", { protocol: "http:", host: "localhost:5173" })).toBe("ws://localhost:5173/api/cameras/cam%201/stream");
    expect(streamUrl("c", { protocol: "https:", host: "x" })).toBe("wss://x/api/cameras/c/stream");
  });

  it("acknowledges a frame once, after drawing, with its exact integers", async () => {
    const { sockets, deps, decodeNow } = setup();
    const drawn: number[] = [];
    const close = openCameraStream("cam1", {
      onStatus: () => undefined,
      onFrame: (f, image) => {
        drawn.push(f.frame_id);
        expect(sockets[0].sent).toEqual([]); // not before drawing
        image.close();
      },
      onSocket: () => undefined,
    }, deps);
    sockets[0].open();
    sockets[0].receive(frame());
    expect(sockets[0].sent).toEqual([]);
    await decodeNow();
    expect(drawn).toEqual([43]);
    expect(sockets[0].sent.map((s) => JSON.parse(s))).toEqual([{ type: "ack", sequence: 17, frame_id: 43, connection_id: 1 }]);
    close();
  });

  it("handles one frame at a time even if a second one arrives early", async () => {
    const { sockets, deps, decodeNow } = setup();
    const drawn: number[] = [];
    const close = openCameraStream("cam1", {
      onStatus: () => undefined,
      onFrame: (f, image) => {
        drawn.push(f.sequence);
        image.close();
      },
      onSocket: () => undefined,
    }, deps);
    sockets[0].open();
    sockets[0].receive(frame({ sequence: 1, frame_id: 10 }));
    sockets[0].receive(frame({ sequence: 2, frame_id: 12 }));
    await decodeNow();
    expect(drawn).toEqual([1]);
    expect(sockets[0].sent).toHaveLength(1);
    await decodeNow();
    expect(drawn).toEqual([1, 2]);
    expect(sockets[0].sent.map((s) => JSON.parse(s).sequence)).toEqual([1, 2]);
    close();
  });

  it("keeps one connection per camera when the screen is reopened", () => {
    const { sockets, deps } = setup();
    const handlers = { onStatus: () => undefined, onFrame: () => undefined, onSocket: () => undefined };
    const closeFirst = openCameraStream("cam1", handlers, deps);
    const closeSecond = openCameraStream("cam1", handlers, deps);
    expect(sockets).toHaveLength(2);
    expect(sockets[0].closedWith).toBe(1000);
    expect(activeStreamCount()).toBe(1);
    closeFirst(); // stale cleanup must not close the newer stream
    expect(sockets[1].closedWith).toBeNull();
    closeSecond();
    expect(activeStreamCount()).toBe(0);
  });

  it("does not acknowledge or draw a frame whose socket was replaced", async () => {
    const { sockets, timers, images, deps, decodeNow } = setup();
    let drawn = 0;
    const close = openCameraStream("cam1", {
      onStatus: () => undefined,
      onFrame: (_f, image) => {
        drawn++;
        image.close();
      },
      onSocket: () => undefined,
    }, deps);
    sockets[0].open();
    sockets[0].receive(frame());
    sockets[0].serverClose(1006);
    timers.shift()?.();
    await decodeNow();
    expect(drawn).toBe(0);
    expect(images[0].closed).toBe(true);
    expect(sockets[0].sent).toEqual([]);
    expect(sockets[1].sent).toEqual([]);
    close();
  });

  it("retries after an abnormal close and stops after 1000 or 1008", () => {
    const { sockets, timers, deps } = setup();
    const states: Array<[SocketState, string | null]> = [];
    const close = openCameraStream("cam1", {
      onStatus: () => undefined,
      onFrame: () => undefined,
      onSocket: (state, reason) => states.push([state, reason]),
    }, deps);
    sockets[0].open();
    sockets[0].serverClose(1006);
    expect(states.at(-1)?.[0]).toBe("retrying");
    timers.shift()?.();
    expect(sockets).toHaveLength(2);
    sockets[1].open();
    sockets[1].serverClose(1008, "Camera client limit reached");
    expect(states.at(-1)).toEqual(["ended", "Camera client limit reached"]);
    expect(timers).toHaveLength(0);
    close();
  });

  it("builds ACKs from frame fields only", () => {
    expect(ackFor(frame({ sequence: 5, frame_id: 9, connection_id: 2 }))).toEqual({ type: "ack", sequence: 5, frame_id: 9, connection_id: 2 });
  });
});
