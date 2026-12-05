# pyglet in PyOut (window mode). Install once:  pip install pyglet
# Tap the screen to move the ball. It bounces off the edges of whatever size the window is.
import pyglet

window = pyglet.window.Window(640, 480, "pyglet in PyOut", resizable=True)
R = 30
ball = pyglet.shapes.Circle(window.width // 2, window.height // 2, R, color=(255, 160, 40))
label = pyglet.text.Label("Tap to move the ball", x=10, y=window.height - 30)
vx, vy = 220, 170

@window.event
def on_resize(width, height):
    label.y = height - 30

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
    if ball.x < R or ball.x > window.width - R:
        vx = -vx
        ball.x = min(max(ball.x, R), window.width - R)
    if ball.y < R or ball.y > window.height - R:
        vy = -vy
        ball.y = min(max(ball.y, R), window.height - R)

pyglet.clock.schedule_interval(update, 1 / 60)
pyglet.app.run()
