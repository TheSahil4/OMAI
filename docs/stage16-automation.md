# Stage 16 local automation

Stage 16 executes validated browser, desktop, window, and approved-root filesystem actions. Every request becomes a typed action plan before execution. The deterministic permission policy classifies risk, blocks credential and security-prompt automation, and binds short-lived confirmation tokens to one exact plan/action/data combination.

## Configuration

Use the `AUTOMATION_*` values documented in `.env.example`. Browser automation uses an isolated OMAI Chromium profile. Filesystem actions resolve paths against `AUTOMATION_ALLOWED_ROOTS`; they reject traversal, unsafe links, conflicts, and system locations. Deletes use the Recycle Bin.

Automation APIs accept local clients only. No browser, desktop, or screen action runs during backend startup. Logs contain IDs, action types, risk, timing, verification, and error codes, but exclude form values, OCR text, passwords, OTPs, clipboard secrets, and screenshots.

## Safety behavior

- Medium-risk actions follow the confirmation configuration; high-risk actions always need an exact, unexpired confirmation.
- Passwords, OTPs, CAPTCHA, UAC approval, credential extraction, security disabling, and hidden automation are blocked.
- Desktop clicks require a current Stage 15 target. Stale targets are recaptured and matched by type, label/text, confidence, visibility, and relative position; ambiguous or out-of-bounds matches are refused.
- Playwright prefers selectors, accessible roles, labels, and text. Coordinates are reserved for revalidated Stage 15 desktop targets.
- Cancel and emergency stop invalidate confirmations, clear plans, cancel active execution, stop Playwright work, and trip the PyAutoGUI stop guard. PyAutoGUI's top-left failsafe remains enabled.
- Pause is honored between actions; resume never replays an already completed action.

## Local verification

Run `poetry run pytest tests/test_stage16_automation.py --basetemp=.test-tmp/stage16` for policy, confirmation, Stage 15 targeting, mocked desktop, Playwright, filesystem, watcher, API, cancellation, and audit-redaction coverage. Live mouse, keyboard, DPI, and multi-monitor checks require an attended manual test and are never run automatically.
