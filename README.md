<p align="center"><img src="docs/icon.png" alt="PyOut icon" width="96"></p>

<h1 align="center">PyOut</h1>

A free, Pydroid-style Python IDE for Android, built to run real Python (with matplotlib, OpenCV, pygame, tkinter and more) on your phone.

<p align="center"><img src="docs/screenshots/pyout.jpg" alt="PyOut running on an Android phone" width="320"></p>

PyOut has two parts that talk to each other on `127.0.0.1`, so **no internet is needed** to run your code:

1. **The app** (Android WebView, `com.andy.pyout`): the editor, the Output screen, the Console and the library manager.
2. **The runner** (`termux/pyout.py`): runs your scripts inside Ubuntu (proot-distro) in Termux and serves the editor at `http://127.0.0.1:8765`.

## Features

**Editor**
- Syntax highlighting, autocomplete (needs `jedi`), tabs, find, undo/redo, symbol bar
- Autosave while you type; Run jumps to Output or Console by itself
- **One morphing Run / Stop button**: tap play, it turns into pause bars while your script runs; tap again to stop
- **Mistake warnings** while you type: yellow marks (pyflakes, needs `pip install pyflakes`) and red marks for syntax errors; tap a mark to read it. Switch in Settings
- Smooth sliding tabs, and a **pip progress bar** (package, MB done / total, speed)
- **Quick tour** the first time you open it (replay: menu > Quick tour, or type `tour` in the Console)
- **Themes**: Monokai, Dracula, One Dark, Nord, Solarized Dark, AMOLED Black, GitHub Light (first-launch welcome screen, change later in the menu)
- **Snippets library**: 13 starter snippets, plus save your own (a selection or a whole file)
- Samples menu with ready-to-run programs (basics, tkinter, pygame, numpy, matplotlib, turtle, OpenCV camera, microphone, GPS) and a **Projects** group (Snake, Simon, Whack-a-mole and more)
- **Example libraries** you download once: Kivy, Open3D, PyTorch, Keras, OpenCV, scikit-learn, pygame, Turtle, Algorithms, Matplotlib (each shows its size; delete one or all)

**Running code**
- Console with `input()` support and a Clear button
- **Desktop tab**: a small Linux desktop inside the app for big windows. Type `desktop` in the Console (or tap the 🖥 button) to send windows and matplotlib plots there, `desktop off` to go back, `help` for the list. Needs once: `apt install -y tigervnc-standalone-server novnc websockify`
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

## Desktop mode and matplotlib windows

With Desktop mode on, tkinter, turtle and Qt windows open on the Desktop tab, and **matplotlib opens its own window** (zoom and pan with its toolbar). matplotlib needs a window toolkit: run once in Ubuntu `apt install -y python3-tk`. To use a real window for one file only, make the first line `# pyout: desktop-plot`. If no toolkit is found, PyOut says so and shows the plot in the Output tab instead. This was tested in a browser against the real runner, but a real matplotlib window has not been tested on a phone yet.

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

## Start PyOut with the right Python

If your libraries live in a virtual environment (for example `tfenv`), start the runner with that Python, or PyOut will say `No module named 'cv2'`:

```
echo "alias pyout='/root/tfenv/bin/python /root/pyout/termux/pyout.py serve'" >> ~/.bashrc
source ~/.bashrc
```

Do not use the Libs tab's quick install for OpenCV: pip may try to build OpenCV 5 from source and break a working install. Use `opencv-python-headless<5` (OpenCV 5 no longer ships the old face detector).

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
