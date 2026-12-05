# Changelog

## 2026-12-05
- Desktop tab: TigerVNC + noVNC inside the app; window scripts run on it while it is on. Windows fill the screen (openbox), Full button hides the top bar, desktop resizes to the screen.

## 2026-12-04
- Experimental **external display** option: set `PYOUT_DISPLAY=:0` to open window scripts in the Termux:X11 app instead of the built-in virtual screen.
- **Pydroid-style Samples screen** with category descriptions, and 14 new free samples: OpenCV (image tricks, camera edges, face detection, color tracker, motion detector, QR reader), TensorFlow (hello, linear fit, XOR, MNIST, TFLite depth) and PyTorch (autograd, CNN on shapes, image classifier). OpenCV, TensorFlow and PyTorch are their own categories.
- **Window mode** for pyglet, Arcade, raylib, Ursina, Panda3D, moderngl, glfw and vispy: the script's own window is shown in the Output tab (software OpenGL on a virtual 800x600 screen), touch acts as the mouse. Two samples added.
- **Vision and AI** menu group with 7 new samples: walking guide, sign trainer, OMNIVISION live, room floor plan (A* path), PyTorch digits, PyTorch check, phone benchmark. The same files are in `examples/`.
- **Automatic backups**: the previous version of a file is saved to `~/.pyout/backups/` when you press Run (newest 15 per file).
- Slim, transparent top bar (smaller menu, `+`, run and stop buttons).
- README: how to start PyOut with a virtual environment, why not to quick-install OpenCV, and how Open3D works on a phone.

## 2026-12-02
- **Open3D** support: draw_geometries / draw / Visualizer shown in the Output tab (real software rendering through Xvfb, with a matplotlib fallback; a black picture counts as a failure and triggers the fallback).
- **Interactive matplotlib**: full-screen plots, pan, pinch zoom, box zoom, Home/Back/Forward, grid, Save PNG, 3D rotate. `plt.show()` now waits until you tap X.
- **Snippets library** in the menu (13 starters + your own).
- **Themes** with a first-launch welcome screen.
- **`pyttsx3`** support through Termux:API (`termux-tts-speak`).
- **`plyer.gps`** support through Termux:API (`termux-location`), plus a GPS sample (tkinter).
- Fix: two writers could collide on the picture file (rare crash back to the simple viewer); each writer now uses its own temp file.
- New helper script `termux/pyout_speak.sh` for speech and location.
- Fix: the Output screen showed the previous picture instead of the newest one when nothing was moving.

## Earlier
- Fix: runner crash from a broken matplotlib hook (indentation).
- matplotlib works even when OpenCV is not installed (Pillow fallback).
- Clear "runner stopped" message when the runner is not running.
- Autosave and auto-switch to Output/Console on Run.
