# PyOut

A free, Pydroid-style Python IDE for Android, built to run real Python (with matplotlib, OpenCV, pygame, tkinter and more) on your phone.

PyOut has two parts that talk to each other on `127.0.0.1`, so **no internet is needed** to run your code:

1. **The app** (Android WebView, `com.andy.pyout`): the editor, the Output screen, the Console and the library manager.
2. **The runner** (`termux/pyout.py`): runs your scripts inside Ubuntu (proot-distro) in Termux and serves the editor at `http://127.0.0.1:8765`.

## Features

**Editor**
- Syntax highlighting, autocomplete (needs `jedi`), tabs, find, undo/redo, symbol bar
- Autosave while you type; Run jumps to Output or Console by itself
- **Themes**: Monokai, Dracula, One Dark, Nord, Solarized Dark, AMOLED Black, GitHub Light (first-launch welcome screen, change later in the menu)
- **Snippets library**: 13 starter snippets, plus save your own (a selection or a whole file)
- Samples menu with ready-to-run programs (basics, tkinter, pygame, numpy, matplotlib, turtle, OpenCV camera, microphone, GPS)

**Running code**
- Console with `input()` support
- **Interactive matplotlib**: full-screen plots with pan, pinch zoom, box zoom, Home / Back / Forward, grid, Save PNG; 3D charts rotate with one finger
- pygame (use `pygame-ce`), tkinter and turtle windows shown in the Output tab, with on-screen keys
- OpenCV with the phone camera (`cv2.VideoCapture(0)`); works for matplotlib even if OpenCV is missing
- Microphone through `sounddevice`
- **Open3D** (`pip install open3d`): `draw_geometries`, `draw` and `Visualizer` show in the Output tab with touch controls (see below)
- Pip library manager

**Phone features** (need the Termux:API app and the helper script, see below)
- `pyttsx3` text-to-speech (`import pyttsx3` works)
- `from plyer import gps` returns the phone location

## Install

1. Install the PyOut app from the **Releases** page.
2. In Termux, clone this repo and run the install script:
   ```
   git clone https://github.com/ANDYJASDFD/pyout.git
   cd pyout
   bash install.sh
   ```
3. Start the runner and open the app:
   ```
   pyout
   ```
   or by hand: `python ~/pyout/termux/pyout.py serve --dir ~/pyout_projects`

Tips: run `termux-wake-lock` so Android doesn't stop Termux, set Termux battery to "Unrestricted", and put big libraries (torch, TensorFlow) in separate virtualenvs: `source ~/myenv/bin/activate` before starting the runner.

## Speech and GPS helper

The runner lives inside Ubuntu, which cannot reach the phone's speaker or GPS. A tiny helper in plain Termux passes the requests along.

1. Install the **Termux:API** app (F-Droid) and in Termux: `pkg install termux-api`
2. Allow Termux:API to use **Location** (Android settings)
3. Open a second Termux session (outside Ubuntu), then:
   ```
   cp /path/to/pyout/termux/pyout_speak.sh ~/pyout_speak.sh
   chmod +x ~/pyout_speak.sh
   ~/pyout_speak.sh
   ```
   Leave it open while you use speech or GPS.

Test the pieces first, in plain Termux: `termux-tts-speak "hello"` and `termux-location -p network`.

```python
import pyttsx3
e = pyttsx3.init()
e.setProperty("rate", 150)      # 200 is normal speed; volume and voices are not supported
e.say("Hello from PyOut")
e.runAndWait()
```

## Interactive plots

When a script calls `plt.show()`, the plot opens full screen and waits until you tap **X** (like on a computer). `plt.show(block=False)` and `plt.pause()` do not wait, so animation loops still work.

| Button | What it does |
|---|---|
| Home | reset the view |
| Back / Forward | go through your previous views |
| Pan | drag with one finger (pinch with two to zoom) |
| Zoom | drag a box to zoom into it |
| Grid | show or hide the grid |
| Save | save a PNG to Downloads |
| X | close the plot and continue the script |

## Open3D

`pip install open3d` works on Python 3.10-3.14 (ARM64 wheels). Processing (point clouds, meshes, ICP, file loading) works as on a computer. For the 3D viewer, PyOut starts a virtual screen (Xvfb) and lets Open3D draw with software OpenGL, then streams the pictures to the Output tab. Run this once in Ubuntu:

```
apt install -y xvfb libgl1 libgl1-mesa-dri libglx-mesa0 libegl1 libx11-6 libxi6 libxrandr2 libxinerama1 libxcursor1 libgomp1
```

Controls: cross button = rotate, magnifier button = move, pinch = zoom, Home = reset the view, grid = coordinate axes, Save = PNG. The first time takes a few seconds while PyOut tests the renderer. If the real renderer cannot start, PyOut says why and shows a simpler look-alike viewer (matplotlib) instead. Set `PYOUT_O3D=simple` to always use the simple viewer.

Not supported yet: animation callbacks, the GUI (`o3d.visualization.gui`) and offscreen rendering APIs.

## Troubleshooting

See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).

## Project layout

```
termux/pyout.py          the runner and the editor UI (one file)
termux/pyout_speak.sh    helper for speech and GPS (runs in plain Termux)
android/                 the Android WebView app
docs/                    extra notes
install.sh               Termux setup
```

## Privacy

Internet access is used only to reach the local runner. The camera and microphone are used only when a script asks for them, and the data stays on the phone.

## License

See [LICENSE](LICENSE).
