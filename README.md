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

## Vision and AI examples

The menu has a **Vision and AI** group (also in `examples/`). They need your camera, OpenCV and, for some, the MiDaS depth model (`midas_small.tflite`) and the voice helper.

| Example | What it does |
|---|---|
| Walking guide | Camera + depth AI: tells you by voice where it is safe to walk (a learning project, not a safety device) |
| Sign trainer | Teach the phone your own hand shapes (any sign language), read them live, build and speak sentences |
| OMNIVISION live | Walk around and watch a 3D map of the room build up, with your path and camera positions |
| Room floor plan | Finds floor and walls in the dots, makes a top-down map and plans an A* path |
| PyTorch digits / check | Train and test small networks with `torch`, `torch.nn`, `torchvision` on the phone's CPU |
| Phone benchmark | Times Python, NumPy, OpenCV and matplotlib |

Honest limits: depth comes from one ordinary camera, so shapes are believable but sizes are approximate and long walks drift.

## Samples, organized like Pydroid (but nothing is premium)

Menu -> Samples opens categories with short descriptions: Basics, Math and data, Games and windows, Camera and sound, **OpenCV** (6 + camera), **TensorFlow** (5), **PyTorch** (5), Phone, Vision and AI, Windows (OpenGL). Tap a lesson to open it in the editor, then press the green play button. The same files are in `examples/lib/`. Samples that download data (MNIST, MobileNet weights) say so in their description; the camera samples need the camera, and the face detector needs OpenCV 4.

## Start PyOut with the right Python

If your libraries live in a virtual environment (for example `tfenv`), start the runner with that Python, or PyOut will say `No module named 'cv2'`:

```
echo "alias pyout='/root/tfenv/bin/python /root/pyout/termux/pyout.py serve'" >> ~/.bashrc
source ~/.bashrc
```

Do not use the Libs tab's quick install for OpenCV: pip may try to build OpenCV 5 from source and break a working install. Use `opencv-python-headless<5` (OpenCV 5 no longer ships the old face detector).

## Window mode (pyglet, Arcade, raylib, Ursina, Panda3D)

Libraries that open their own OpenGL window now work too. PyOut detects `import pyglet`, `arcade`, `pyray`/`raylib`, `ursina`, `panda3d`, `moderngl`, `glfw` or `vispy`, starts a virtual screen with software OpenGL, and shows it in the Output tab. Touch becomes the mouse.

```
apt install -y xvfb xdotool libgl1 libgl1-mesa-dri libglx-mesa0
pip install pyglet arcade
```

Honest limits: no GPU, so simple 2D scenes are smooth and heavy 3D is slow. Some libraries may have no ARM wheel for your Python version (Ursina and Panda3D are the likeliest to fail). The virtual screen is 800x600 for these scripts, so open windows of that size or smaller.

### Optional: use the Termux:X11 app as the display (experimental)

Instead of the built-in virtual screen, windows can open in the real Termux:X11 app (separate app, so you switch to it to see the window). In plain Termux: `pkg install x11-repo termux-x11-nightly`, install the Termux:X11 app from its GitHub releases, run `termux-x11 :0 &` and open the app. Then log in with `proot-distro login ubuntu --shared-tmp` and start PyOut with `PYOUT_DISPLAY=:0 pyout`. Tkinter, turtle, Qt, pyglet, Arcade and similar windows then open there. PyOut does not copy this display into the Output tab, and touch goes to the Termux:X11 app. Leave `PYOUT_DISPLAY` unset for the normal in-app window mode.

## Automatic backups

Each time you press Run and the file changed, the previous version is kept in `~/.pyout/backups/` (newest 15 per file).

## How PyOut runs Open3D on a phone

Open3D has no Android build, but PyOut runs real Ubuntu inside Termux, so pip finds the normal Linux ARM wheel. Open3D wants a window and OpenGL, so PyOut gives it a virtual screen (Xvfb) with software OpenGL, captures what it draws and sends it to the app as a picture, and maps your touches to rotate and zoom.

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

## Desktop tab (experimental)

Menu > **Desktop** opens a real Linux desktop inside PyOut (TigerVNC + noVNC, all on 127.0.0.1).
While it is running, scripts that open their own window (tkinter, pyglet, Arcade, Ursina...) show up there instead of the small preview, and you can touch and type in it.

Install once, inside Ubuntu:

    apt install -y tigervnc-standalone-server novnc websockify openbox

If something is missing, the Desktop screen prints the exact command. Tap **Stop desktop** to shut it down.
