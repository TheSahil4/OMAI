import { API_BASE_URL } from "../api";

export interface BoundingBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface MonitorDescriptor {
  monitor_id: number;
  name: string;
  x: number;
  y: number;
  width: number;
  height: number;
  is_primary: boolean;
  dpi_scale: number;
}

export interface OCRTextBlock {
  block_id: string;
  text: string;
  bounding_box: BoundingBox;
  confidence: number;
  language: string;
  redacted: boolean;
}

export interface TargetDescriptor {
  target_id: string;
  target_type: string;
  label: string | null;
  text: string | null;
  bounding_box: BoundingBox;
  center_x: number;
  center_y: number;
  monitor_id: number | null;
  confidence: number;
  parent_id: string | null;
  children: string[];
  z_order: number;
  visible: boolean;
  enabled_guess: boolean | null;
  source: string;
  frame_id: string;
  captured_at: string;
}

export interface VisionResult {
  frame_id: string;
  captured_at: string;
  summary: string;
  monitor_id: number | null;
  image_width: number;
  image_height: number;
  image_hash: string;
  text: string;
  text_blocks: OCRTextBlock[];
  elements: TargetDescriptor[];
  relationships: {
    source_id: string;
    target_id: string;
    relationship: string;
    confidence: number;
  }[];
  warnings: string[];
  redaction_applied: boolean;
  preview_png_base64: string | null;
}

export interface VisionHealth {
  status: string;
  tesseract: string;
  configured_languages: string[];
  capture_active: boolean;
}

export interface VisionClient {
  health(signal?: AbortSignal): Promise<VisionHealth>;
  monitors(signal?: AbortSignal): Promise<MonitorDescriptor[]>;
  capture(
    monitorId: number,
    region: BoundingBox | null,
    signal?: AbortSignal,
  ): Promise<VisionResult>;
  analyzeUpload(file: File, signal?: AbortSignal): Promise<VisionResult>;
  stream(
    monitorId: number,
    onFrame: (result: VisionResult) => void,
    onError: () => void,
  ): () => void;
}

async function parseResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    let message = `Vision request failed (${response.status})`;
    try {
      const payload = (await response.json()) as {
        detail?: string | { message?: string };
      };
      const detail = payload.detail;
      message =
        typeof detail === "string" ? detail : (detail?.message ?? message);
    } catch {
      // The status remains sufficient when a proxy returns non-JSON.
    }
    throw new Error(message);
  }
  return (await response.json()) as T;
}

export const visionService: VisionClient = {
  async health(signal) {
    return parseResponse(
      await fetch(`${API_BASE_URL}/api/v1/vision/health`, { signal }),
    );
  },
  async monitors(signal) {
    return parseResponse(
      await fetch(`${API_BASE_URL}/api/v1/vision/monitors`, { signal }),
    );
  },
  async capture(monitorId, region, signal) {
    return parseResponse(
      await fetch(`${API_BASE_URL}/api/v1/vision/capture`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          monitor_id: monitorId,
          region,
          include_ocr: true,
          include_analysis: true,
          include_preview: true,
        }),
        signal,
      }),
    );
  },
  async analyzeUpload(file, signal) {
    const body = new FormData();
    body.append("image", file);
    return parseResponse(
      await fetch(
        `${API_BASE_URL}/api/v1/vision/analyze-upload?include_preview=true`,
        { method: "POST", body, signal },
      ),
    );
  },
  stream(monitorId, onFrame, onError) {
    const url = new URL(`${API_BASE_URL}/api/v1/vision/stream`);
    url.searchParams.set("monitor_id", String(monitorId));
    url.searchParams.set("fps", "1");
    url.searchParams.set("include_preview", "true");
    const source = new EventSource(url);
    source.addEventListener("frame", (event) => {
      if (event instanceof MessageEvent) {
        onFrame(JSON.parse(String(event.data)) as VisionResult);
      }
    });
    source.addEventListener("error", onError);
    return () => source.close();
  },
};
