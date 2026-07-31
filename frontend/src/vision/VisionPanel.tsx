import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type CSSProperties,
} from "react";

import {
  visionService,
  type BoundingBox,
  type MonitorDescriptor,
  type TargetDescriptor,
  type VisionClient,
  type VisionHealth,
  type VisionResult,
} from "./VisionService";

interface Props {
  service?: VisionClient;
}

const emptyRegion = { x: "", y: "", width: "", height: "" };

export function VisionPanel({ service = visionService }: Props) {
  const [health, setHealth] = useState<VisionHealth | null>(null);
  const [monitors, setMonitors] = useState<MonitorDescriptor[]>([]);
  const [monitorId, setMonitorId] = useState(1);
  const [region, setRegion] = useState(emptyRegion);
  const [result, setResult] = useState<VisionResult | null>(null);
  const [selected, setSelected] = useState<TargetDescriptor | null>(null);
  const [showBoxes, setShowBoxes] = useState(true);
  const [busy, setBusy] = useState(false);
  const [realtime, setRealtime] = useState(false);
  const [error, setError] = useState("");
  const stopStream = useRef<null | (() => void)>(null);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.all([
      service.health(controller.signal),
      service.monitors(controller.signal),
    ])
      .then(([nextHealth, nextMonitors]) => {
        setHealth(nextHealth);
        setMonitors(nextMonitors);
        const primary = nextMonitors.find((monitor) => monitor.is_primary);
        if (primary) setMonitorId(primary.monitor_id);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "Backend unavailable");
        }
      });
    return () => {
      controller.abort();
      stopStream.current?.();
    };
  }, [service]);

  const selectedRegion = (): BoundingBox | null => {
    if (Object.values(region).every((value) => value === "")) return null;
    const parsed = {
      x: Number(region.x),
      y: Number(region.y),
      width: Number(region.width),
      height: Number(region.height),
    };
    return Object.values(parsed).every(Number.isFinite) &&
      parsed.width > 0 &&
      parsed.height > 0
      ? parsed
      : null;
  };

  const run = async (action: () => Promise<VisionResult>) => {
    setBusy(true);
    setError("");
    try {
      const next = await action();
      setResult(next);
      setSelected(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Vision request failed");
    } finally {
      setBusy(false);
    }
  };

  const upload = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (file) void run(() => service.analyzeUpload(file));
    event.target.value = "";
  };

  const toggleRealtime = () => {
    if (realtime) {
      stopStream.current?.();
      stopStream.current = null;
      setRealtime(false);
      return;
    }
    setError("");
    stopStream.current = service.stream(
      monitorId,
      (frame) => {
        setResult(frame);
        setSelected(null);
      },
      () => {
        stopStream.current?.();
        stopStream.current = null;
        setRealtime(false);
        setError("Real-time screen analysis stopped.");
      },
    );
    setRealtime(true);
  };

  const preview =
    result?.preview_png_base64 === null || result?.preview_png_base64 === undefined
      ? null
      : `data:image/png;base64,${result.preview_png_base64}`;

  return (
    <section className="vision-panel" aria-labelledby="vision-title">
      <header className="vision-panel__header">
        <div>
          <p className="eyebrow">OMAI LOCAL VISION</p>
          <h2 id="vision-title">Screen understanding</h2>
        </div>
        <span className={realtime ? "vision-active" : "vision-idle"}>
          {realtime ? "Screen capture active" : "Capture idle"}
        </span>
      </header>

      <p className="vision-privacy">
        Screens may contain sensitive data. Capture runs only when requested,
        stays local, and is not stored by default. Redaction is best-effort.
      </p>

      <div className="vision-controls">
        <label>
          Monitor
          <select
            aria-label="Monitor"
            value={monitorId}
            onChange={(event) => setMonitorId(Number(event.target.value))}
          >
            {monitors.map((monitor) => (
              <option key={monitor.monitor_id} value={monitor.monitor_id}>
                {monitor.name} · {monitor.width}×{monitor.height}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          disabled={busy || realtime}
          onClick={() =>
            void run(() => service.capture(monitorId, selectedRegion()))
          }
        >
          {busy ? "Analyzing…" : "Capture Screen"}
        </button>
        <label className="vision-upload">
          Analyze Image
          <input
            aria-label="Analyze Image"
            type="file"
            accept="image/png,image/jpeg"
            onChange={upload}
          />
        </label>
        <button type="button" onClick={toggleRealtime}>
          {realtime ? "Stop Real-time" : "Start Real-time"}
        </button>
        <button
          type="button"
          onClick={() => {
            setResult(null);
            setSelected(null);
            setError("");
          }}
        >
          Clear result
        </button>
      </div>

      <details className="vision-advanced">
        <summary>Advanced capture</summary>
        <div className="vision-region">
          {(["x", "y", "width", "height"] as const).map((field) => (
            <label key={field}>
              {field.toUpperCase()}
              <input
                aria-label={`Region ${field}`}
                type="number"
                value={region[field]}
                onChange={(event) =>
                  setRegion((current) => ({
                    ...current,
                    [field]: event.target.value,
                  }))
                }
              />
            </label>
          ))}
          <span>Debug image storage: disabled</span>
        </div>
      </details>

      <div className="vision-meta">
        <span>OCR: {health?.tesseract ?? "Checking"}</span>
        <label>
          <input
            type="checkbox"
            checked={showBoxes}
            onChange={(event) => setShowBoxes(event.target.checked)}
          />
          Bounding boxes
        </label>
      </div>

      {error ? <p className="vision-error" role="alert">{error}</p> : null}
      {result?.warnings.map((warning) => (
        <p className="vision-warning" role="status" key={warning}>{warning}</p>
      ))}

      <div className="vision-workspace">
        <div className="vision-preview" data-testid="vision-preview">
          {preview && result ? (
            <>
              <img src={preview} alt="Local screen analysis preview" />
              {showBoxes ? (
                <div className="vision-overlay">
                  {result.elements.map((element) => (
                    <button
                      type="button"
                      key={element.target_id}
                      aria-label={`Select ${element.label ?? element.target_type}`}
                      className={
                        selected?.target_id === element.target_id
                          ? "vision-box vision-box--selected"
                          : "vision-box"
                      }
                      style={boxStyle(element.bounding_box, result)}
                      onClick={() => setSelected(element)}
                      title={`${element.target_type} · ${Math.round(element.confidence * 100)}%`}
                    >
                      <span>{element.label ?? element.target_type}</span>
                    </button>
                  ))}
                </div>
              ) : null}
            </>
          ) : (
            <p>No visual frame analyzed yet.</p>
          )}
        </div>

        <aside className="vision-results">
          <section>
            <h3>Extracted text</h3>
            <p>{result?.text || "No OCR text detected."}</p>
          </section>
          <section>
            <h3>Structured elements</h3>
            {result?.elements.length ? (
              <ul>
                {result.elements.map((element) => (
                  <li key={element.target_id}>
                    <button type="button" onClick={() => setSelected(element)}>
                      {element.label ?? element.target_type}
                      <span>{Math.round(element.confidence * 100)}%</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p>No visual elements detected.</p>
            )}
          </section>
          {selected ? (
            <section data-testid="selected-target">
              <h3>Selected target</h3>
              <dl>
                <dt>Type</dt><dd>{selected.target_type}</dd>
                <dt>Target ID</dt><dd>{selected.target_id}</dd>
                <dt>Center</dt><dd>{selected.center_x}, {selected.center_y}</dd>
                <dt>Parent</dt><dd>{selected.parent_id ?? "None"}</dd>
                <dt>Visible</dt><dd>{String(selected.visible)}</dd>
              </dl>
            </section>
          ) : null}
        </aside>
      </div>
    </section>
  );
}

function boxStyle(box: BoundingBox, result: VisionResult): CSSProperties {
  return {
    left: `${(box.x / result.image_width) * 100}%`,
    top: `${(box.y / result.image_height) * 100}%`,
    width: `${(box.width / result.image_width) * 100}%`,
    height: `${(box.height / result.image_height) * 100}%`,
  };
}
