import textual.app
from textual.widgets import Static
from textual.compose import ComposeResult

class KeyboardTest(textual.app.App):
    BINDINGS = [
        ("w", "move_up", "Вверх"),
        ("s", "move_down", "Вниз"),
        ("a", "move_left", "Влево"),
        ("d", "move_right", "Вправо"),
        ("q", "quit", "Выход"),
    ]

    def compose(self) -> ComposeResult:
        yield Static(self.render_status(), id="status_display")

    def render_status(self) -> str:
        return "Press W/A/S/D or Q to test input."

    def on_action_move_up(self) -> None:
        self.increment_and_display("W", "Вверх")

    def on_action_move_down(self) -> None:
        self.increment_and_display("S", "Вниз")

    def on_action_move_left(self) -> None:
        self.increment_and_display("A", "Влево")

    def on_action_move_right(self) -> None:
        self.increment_and_display("D", "Вправо")

    def increment_and_display(self, key: str, action: str) -> None:
        if not hasattr(self, 'counters'):
            self.counters = {'W': 0, 'A': 0, 'S': 0, 'D': 0}

        self.counters[key] += 1
        new_status = f"{key} — {action} (нажатий: {self.counters[key]})"
        self.query_one("#status_display").update(new_status)

if __name__ == "__main__":
    KeyboardTest().run()
