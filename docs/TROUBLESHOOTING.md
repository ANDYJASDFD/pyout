# Troubleshooting

**Run does nothing / blank Console**
The runner is not running (Android may have stopped Termux). Open Termux and start it again with `pyout`. Use `termux-wake-lock` and set Termux battery to "Unrestricted".

**`OSError: [Errno 98] Address already in use`**
An old runner is still running. Stop it, then start again:
```
pkill -f "pyout.py serve"
```

**`pip install pygame` fails to build on Python 3.14**
The original pygame has no wheel for 3.14. Use the fork, which keeps `import pygame`:
```
pip install pygame-ce
```

**Externally-managed-environment error from pip**
Use `python -m pip install --break-system-packages <package>`, or install inside a virtualenv.

**The "jedi not installed" message**
`pip` and `python` can point at different environments. Install with the same Python that runs the runner: `python -m pip install jedi`.

**`ModuleNotFoundError: No module named 'cv2'`**
Start the runner from the virtualenv that has OpenCV: `source ~/myenv/bin/activate`. matplotlib works without it.

**No sound from `pyttsx3` / no location from `plyer.gps`**
- Test in plain Termux first: `termux-tts-speak "hello"` and `termux-location -p network`.
- Check that the helper `~/pyout_speak.sh` is running in a second Termux session.
- Termux:API needs the Location permission.

**Copying a new `pyout.py` over the old one**
Always check the size first with `wc -l`, and make a backup (`cp pyout.py pyout.py.bak`). Never copy an older version over a newer one.

**Plot never closes the script**
`plt.show()` waits until you tap X in the plot toolbar. Use `plt.show(block=False)` if you do not want to wait.

**Open3D shows "real Open3D drawing is not available"**
Install the graphics libraries once in Ubuntu, then run your script again (the check repeats after two minutes, or delete `~/.pyout/o3d2.ok`):
```
apt install -y xvfb libgl1 libgl1-mesa-dri libglx-mesa0 libegl1 libx11-6 libxi6 libxrandr2 libxinerama1 libxcursor1 libgomp1
```
If `import open3d` itself fails, paste the error: it usually names a missing `.so` library to install.
