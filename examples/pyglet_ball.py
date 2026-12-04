# pyglet in PyOut (window mode). Install once:  pip install pyglet
# Tap the screen to move the ball.
import pyglet

window = pyglet.window.Window(640, 480, "pyglet in PyOut")
ball = pyglet.shapes.Circle(320, 240, 30, color=(255, 160, 40))
label = pyglet.text.Label("Tap to move the ball", x=10, y=450)
vx, vy = 180, 140

@window.event
def on_draw():
    window.clear()
    ball.draw()
    label.draw()

@window.event
def on_mouse_press(x, y, button, modifiers):
    ball.x, ball.y = x, y

def update(dt):
    global vx, vy
    ball.x += vx * dt
    ball.y += vy * dt
    if ball.x < 30 or ball.x > 610: vx = -vx
    if ball.y < 30 or ball.y > 450: vy = -vy

pyglet.clock.schedule_interval(update, 1 / 60)
pyglet.app.run()
