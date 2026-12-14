# Changelog

## v21 to v34
- **Quick tour** (v34): the first time you open PyOut it points at the menu, Samples, Desktop, Settings, Libs, Run, symbol keys, Output and Console. Replay it from menu > Quick tour or by typing `tour` in the Console.
- **Desktop command** (v34): type `desktop` in the Console (or tap the 🖥 button) to send windows and matplotlib plots to the Desktop tab; `desktop off` goes back; `help` lists commands. A colon (`:desktop`) works even while a script runs.
- **Real matplotlib windows** (v34): in Desktop mode matplotlib opens its own window (needs `python3-tk` in Ubuntu). Add `# pyout: desktop-plot` as the first line to force it for one file. Without a window toolkit PyOut says so and uses the Output tab.
- Console layout fix (v34): the text box has its own line, the 🖥 / Clear / Send buttons sit below it, so nothing is cut off on narrow screens.
- **Mistake warnings** (v32, v33): yellow marks for pyflakes findings, red for syntax errors, tap a mark to read it. Switch in Settings. `from x import *` no longer fills the file with yellow marks.
- **Console Clear button** (v31).
- **Floating Run button** (v30): bottom right on the Editor, moves to the top bar on Output and Console, hidden on Libs.
- **Smooth tabs** (v29) and **pip progress bar** (v29): package name, MB done / total and speed.
- **Morphing Run / Stop button** (v28): play blurs into pause bars; tap again to stop.
- **Example libraries** in Samples (v21 and later): Kivy, Open3D, PyTorch, Keras, OpenCV, scikit-learn, pygame, Turtle, Algorithms, Matplotlib. Download once, delete one or all.
- **Projects group** in Samples: Snake, Simon, Whack-a-mole, Bounce, 3D walker, digit drawing, MyFont, sound projects, OpenCV squares and picture border.
- Open3D GUI scripts run in window mode. Turtle and tkinter demos run in the Output tab or the Desktop.
- Tested in a desktop browser against the real runner; phone-tested by the author on one phone. A real matplotlib window was not tested before release.

## 2026-12-07
- Kivy scripts are now handed to the **PyOut Lite** app (real phone GPU) when you press Run. If Lite is not installed or cannot be opened, they run in the Desktop/Output window as before. Add `# pyout: desktop` to a script to keep it in Termux, or create `~/.pyout/lite.off` to turn the handoff off.
- New `/lite/code` endpoint: Lite fetches the code from PyOut at http://127.0.0.1:8765.
- PyOut Lite 0.5: when a script sent from PyOut ends (or you press Back), Lite sends its printed output and errors to PyOut (`/lite/done`) and opens PyOut again.
- `--user 0` fix for starting Lite from Termux; clearer error message when Lite cannot be opened.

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
