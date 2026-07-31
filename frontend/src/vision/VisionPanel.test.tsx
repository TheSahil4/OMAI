// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { VisionPanel } from "./VisionPanel";
import type {
  VisionClient,
  VisionHealth,
  VisionResult,
} from "./VisionService";

const result: VisionResult = {
  frame_id: "frame-1",
  captured_at: "2026-07-31T00:00:00Z",
  summary: "A screen with one button.",
  monitor_id: 1,
  image_width: 200,
  image_height: 100,
  image_hash: "abc",
  text: "Continue",
  text_blocks: [
    {
      block_id: "text-1",
      text: "Continue",
      bounding_box: { x: 50, y: 30, width: 70, height: 20 },
      confidence: 0.94,
      language: "eng",
      redacted: false,
    },
  ],
  elements: [
    {
      target_id: "frame-1-target-1",
      target_type: "button",
      label: "Continue",
      text: "Continue",
      bounding_box: { x: 40, y: 20, width: 100, height: 45 },
      center_x: 90,
      center_y: 42,
      monitor_id: 1,
      confidence: 0.9,
      parent_id: null,
      children: [],
      z_order: 0,
      visible: true,
      enabled_guess: true,
      source: "opencv",
      frame_id: "frame-1",
      captured_at: "2026-07-31T00:00:00Z",
    },
  ],
  relationships: [],
  warnings: [],
  redaction_applied: false,
  preview_png_base64: "aW1hZ2U=",
};

const health: VisionHealth = {
  status: "READY",
  tesseract: "READY",
  configured_languages: ["eng"],
  capture_active: false,
};

function service(overrides: Partial<VisionClient> = {}): VisionClient {
  return {
    health: vi.fn().mockResolvedValue(health),
    monitors: vi.fn().mockResolvedValue([
      {
        monitor_id: 1,
        name: "Primary",
        x: 0,
        y: 0,
        width: 1920,
        height: 1080,
        is_primary: true,
        dpi_scale: 1,
      },
      {
        monitor_id: 2,
        name: "Secondary",
        x: -1280,
        y: 0,
        width: 1280,
        height: 1024,
        is_primary: false,
        dpi_scale: 1.25,
      },
    ]),
    capture: vi.fn().mockResolvedValue(result),
    analyzeUpload: vi.fn().mockResolvedValue(result),
    stream: vi.fn(() => vi.fn()),
    ...overrides,
  };
}

afterEach(cleanup);

describe("VisionPanel", () => {
  it("loads monitors, captures, renders OCR and selects an overlay target", async () => {
    const captureSpy = vi.fn<VisionClient["capture"]>().mockResolvedValue(result);
    const client = service({ capture: captureSpy });
    render(<VisionPanel service={client} />);
    expect(
      screen.getByText(/Screens may contain sensitive data/i),
    ).toBeTruthy();
    await screen.findByRole("option", { name: /Secondary/ });
    fireEvent.change(screen.getByLabelText("Monitor"), {
      target: { value: "2" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Capture Screen" }));
    await screen.findByAltText("Local screen analysis preview");
    expect(captureSpy).toHaveBeenCalledWith(2, null);
    expect(screen.getByAltText("Local screen analysis preview")).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Select Continue"));
    expect(screen.getByTestId("selected-target").textContent).toContain(
      "frame-1-target-1",
    );
  });

  it("uploads an image, toggles boxes, and clears the result", async () => {
    const uploadSpy = vi
      .fn<VisionClient["analyzeUpload"]>()
      .mockResolvedValue(result);
    const client = service({ analyzeUpload: uploadSpy });
    render(<VisionPanel service={client} />);
    await screen.findByText("OCR: READY");
    const file = new File(["pixels"], "screen.png", { type: "image/png" });
    fireEvent.change(screen.getByLabelText("Analyze Image"), {
      target: { files: [file] },
    });
    await waitFor(() => expect(uploadSpy).toHaveBeenCalledWith(file));
    await screen.findByAltText("Local screen analysis preview");
    fireEvent.click(screen.getByLabelText("Bounding boxes"));
    expect(screen.queryByLabelText("Select Continue")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Clear result" }));
    expect(screen.getByText("No visual frame analyzed yet.")).toBeTruthy();
  });

  it("shows empty results, unavailable OCR, and backend errors", async () => {
    const empty = { ...result, text: "", elements: [], preview_png_base64: null };
    const client = service({
      health: vi.fn().mockResolvedValue({ ...health, tesseract: "NOT_READY" }),
      capture: vi.fn().mockResolvedValue(empty),
    });
    render(<VisionPanel service={client} />);
    await screen.findByText("OCR: NOT_READY");
    fireEvent.click(screen.getByRole("button", { name: "Capture Screen" }));
    await screen.findByText("No OCR text detected.");
    expect(screen.getByText("No visual elements detected.")).toBeTruthy();
    cleanup();

    render(
      <VisionPanel
        service={service({
          health: vi.fn().mockRejectedValue(new Error("Backend unavailable")),
        })}
      />,
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Backend unavailable",
    );
  });

  it("starts, stops, and cleans up real-time capture on unmount", async () => {
    const stop = vi.fn();
    const stream = vi.fn(
      (
        _monitorId: number,
        onFrame: (value: VisionResult) => void,
      ) => {
        onFrame(result);
        return stop;
      },
    );
    const view = render(<VisionPanel service={service({ stream })} />);
    await screen.findByText("OCR: READY");
    fireEvent.click(screen.getByRole("button", { name: "Start Real-time" }));
    expect(screen.getByText("Screen capture active")).toBeTruthy();
    expect(screen.getByAltText("Local screen analysis preview")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop Real-time" }));
    expect(stop).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Start Real-time" }));
    view.unmount();
    expect(stop).toHaveBeenCalledTimes(2);
  });
});
