from __future__ import annotations

import argparse
import tkinter as tk

import pyautogui


def main() -> None:
    parser = argparse.ArgumentParser(description="Attended Stage 16 mouse and keyboard smoke test.")
    parser.add_argument("--confirm-live-input", action="store_true")
    args = parser.parse_args()
    if not args.confirm_live_input:
        raise SystemExit("Refusing live input. Re-run with --confirm-live-input while attending the test window.")

    pyautogui.FAILSAFE = True
    window = tk.Tk()
    window.title("OMAI Stage 16 Safe Desktop Test")
    window.attributes("-topmost", True)
    window.geometry("520x220+180+180")
    tk.Label(window, text="Keep this dedicated test window visible. Move the pointer top-left to abort.").pack(pady=18)
    entry = tk.Entry(window, width=48)
    entry.pack(pady=12)
    status = tk.Label(window, text="Waiting for attended test…")
    status.pack(pady=12)

    def run_input() -> None:
        window.update_idletasks()
        x = entry.winfo_rootx() + entry.winfo_width() // 2
        y = entry.winfo_rooty() + entry.winfo_height() // 2
        try:
            pyautogui.moveTo(x, y, duration=0.4)
            pyautogui.click()
            pyautogui.write("OMAI Stage 16 safe keyboard test", interval=0.03)
            passed = entry.get() == "OMAI Stage 16 safe keyboard test"
            status.configure(text="PASS — dedicated window received safe input." if passed else "FAIL — text mismatch.")
            print({"live_mouse": passed, "live_keyboard": passed, "failsafe": pyautogui.FAILSAFE})
        except pyautogui.FailSafeException:
            status.configure(text="EMERGENCY STOP — PyAutoGUI top-left failsafe activated.")
            print({"live_mouse": False, "live_keyboard": False, "failsafe_activated": True})
        finally:
            window.after(3_000, window.destroy)

    window.after(1_500, run_input)
    window.mainloop()


if __name__ == "__main__":
    main()
