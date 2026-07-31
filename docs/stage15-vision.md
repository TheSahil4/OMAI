# Stage 15 local vision

OMAI vision is observation-only. It captures a screen only after an explicit API
or UI request; it does not click, type, or automate another application.

The local endpoints are under `/api/v1/vision`: `health`, `monitors`, `capture`,
`analyze`, `ocr`, `analyze-upload`, and the bounded `stream` SSE endpoint.
Capture and upload responses omit image pixels unless a preview is explicitly
requested. Debug-image storage is disabled by default.

Tesseract is the primary OCR engine. Set `VISION_TESSERACT_CMD` only when it is
not on `PATH` or in a standard Windows installation directory. English is the
default. After manually installing Hindi trained data, set
`VISION_OCR_LANGUAGES=eng+hin`. EasyOCR is lazy, optional, GPU-off by default,
and never downloads models automatically.

Sensitive-text redaction is best-effort. It recognizes common email, phone,
payment-card, OTP, secret, and API-key-like patterns, but cannot guarantee that
all sensitive content is found. Exclusion regions are the reliable option for
known sensitive areas.

Real-time mode defaults to one frame per second, never has more than one frame
in analysis, skips identical frames, and closes when the client disconnects.
The generated `TargetDescriptor` is the stable observation contract for a later
stage; Stage 15 contains no action implementation.
