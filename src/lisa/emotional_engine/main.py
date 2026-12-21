
from textual.app import App, ComposeResult
from textual.widgets import Static
import random
import yaml


class CoordinatePlane(Static):
    def check_collision(self) -> str:
        gx, gy = self.green_point

        for point in self.blue_points:
            if gx == point[0] and gy == point[1]:
                return point[2]

        return "Зелёная точка пока не достигла ни одной синей."
    
    def on_mount(self) -> None:
        # Границы координатной плоскости
        self.x_min = -9
        self.x_max = 9
        self.y_min = -9
        self.y_max = 9

        # Неподвижные тестовые точки
        self.blue_points = [
            (random.randint(self.x_min, self.x_max),
             random.randint(self.y_min, self.y_max))
            for _ in range(12)
        ]

        # Подвижная точка — пока находится в центре
        self.green_point = (0, 0)

        self.draw_plane()

    def move_point(self, dx: int, dy: int) -> None:
        gx, gy = self.green_point
        new_gx = gx + dx
        new_gy = gy + dy

        # Check boundaries
        if self.x_min <= new_gx <= self.x_max and self.y_min <= new_gy <= self.y_max:
            self.green_point = (new_gx, new_gy)

    def draw_plane(self) -> None:
        width = self.x_max - self.x_min + 1
        height = self.y_max - self.y_min + 1

        grid = [["·" for _ in range(width)]
                for _ in range(height)]

        # Горизонтальная и вертикальная оси
        zero_x = -self.x_min
        zero_y = self.y_max

        for x in range(width):
            grid[zero_y][x] = "─"

        for y in range(height):
            grid[y][zero_x] = "│"

        grid[zero_y][zero_x] = "┼"

        # Синие неподвижные точки
        for x, y in self.blue_points:
            col = x - self.x_min
            row = self.y_max - y
            grid[row][col] = "B"

        # Зелёная точка
        gx, gy = self.green_point
        col = gx - self.x_min
        row = self.y_max - gy
        grid[row][col] = "G"

        # Подписи координат
        lines = []

        for row_index, row in enumerate(grid):
            y_value = self.y_max - row_index
            rendered_row = []

            for cell in row:
                if cell == "B":
                    rendered_row.append("[blue] ● [/blue]")
                elif cell == "G":
                    rendered_row.append("[green] ● [/green]")
                else:
                    rendered_row.append(f" {cell} ")

            lines.append(f"{y_value:>3} " + "".join(rendered_row))

        x_labels = "    " + "".join(
            f"{x:^3}" for x in range(self.x_min, self.x_max + 1)
        )

        # Подписи оси X
        x_labels = "    " + "".join(
            f"{x:^3}" for x in range(self.x_min, self.x_max + 1)
        )

        self.update(
            "\n".join(lines) + "\n" + x_labels
        )


class CoordinateMonitor(App):
    CSS = """
    Screen {
        align: center middle;
    }

    CoordinatePlane {
        width: auto;
        height: auto;
        border: round green;
        padding: 1 2;
    }

    #legend {
        width: auto;
        height: 3;
        content-align: center middle;
        margin-top: 1;
    }
    """

    def compose(self) -> ComposeResult:
        yield CoordinatePlane()
        yield Static(
            "Текущая эмоция: {}",
            id="legend"
        )

    def _move_point_and_update(self, dx: int, dy: int) -> None:
        """Helper method to handle movement and UI refresh."""
        plane = self.query_one(CoordinatePlane)
        legend = self.query_one("#legend", Static)

        plane.move_point(dx, dy)
        plane.draw_plane()
        legend.update(plane.check_collision())

    def action_w(self) -> None:
        self._move_point_and_update(0, 1)

    def action_s(self) -> None:
        self._move_point_and_update(0, -1)

    def action_a(self) -> None:
        self._move_point_and_update(-1, 0)

    def action_d(self) -> None:
        self._move_point_and_update(1, 0)

    def on_mount(self) -> None:
        self.set_bindings(["w:action_w", "s:action_s", "a:action_a", "d:action_d"])
        self.set_interval(0.1, self.update_legend)

    def on_key_pressed(self, event: str) -> None:
        plane = self.query_one(CoordinatePlane)
        legend = self.query_one("#legend", Static)

        legend.update(plane.check_collision())


if __name__ == "__main__":
    CoordinateMonitor().run()
