# Arcade in PyOut (window mode). Install once:  pip install arcade
# Tap the screen to move the ball.
import arcade

class Game(arcade.Window):
    def __init__(self):
        super().__init__(640, 480, "arcade in PyOut")
        self.x, self.y, self.vx, self.vy = 320, 240, 180, 140
        self.text = arcade.Text("Tap to move the ball", 10, 450, arcade.color.WHITE, 14)
        self.background_color = arcade.color.DARK_SLATE_BLUE

    def on_draw(self):
        self.clear()
        arcade.draw_circle_filled(self.x, self.y, 30, arcade.color.ORANGE)
        self.text.draw()

    def on_update(self, dt):
        self.x += self.vx * dt
        self.y += self.vy * dt
        if self.x < 30 or self.x > 610: self.vx = -self.vx
        if self.y < 30 or self.y > 450: self.vy = -self.vy

    def on_mouse_press(self, x, y, button, modifiers):
        self.x, self.y = x, y

Game()
arcade.run()
