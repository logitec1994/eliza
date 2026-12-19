from dataclasses import dataclass

@dataclass
class Vector2D:
    x: float = 0.0
    y: float = 0.0

    def __add__(self, other):
        if isinstance(other, Vector2D):
            return Vector2D(self.x + other.x, self.y + other.y)
        return NotImplemented

    def shift(self, other: 'Vector2D') -> None:
        """
        Mutably adds the components of another Vector2D to this vector.
        This performs an immediate, absolute translation/addition.
        """
        self.x += other.x
        self.y += other.y

    def scale(self, scalar: float) -> 'Vector2D':
        return Vector2D(self.x * scalar, self.y * scalar)

    def magnitude(self) -> float:
        # Calculates the Euclidean magnitude (length) of the 2D vector.
        return (self.x**2 + self.y**2)**0.5

    def move_to(self, target: 'Vector2D', step: float = 1.0) -> None:
        """
        Mutably moves the vector incrementally towards the target vector.
        The 'step' defines how much of the remaining distance to cover in this movement.
        """
        dx = target.x - self.x
        dy = target.y - self.y
        distance = (dx**2 + dy**2)**0.5

        if distance == 0.0:
            return

        # Calculate normalized direction vector
        unit_dx = dx / distance
        unit_dy = dy / distance

        # Calculate displacement vector (unit vector * step)
        displacement_x = unit_dx * step
        displacement_y = unit_dy * step

        # Apply displacement
        self.x += displacement_x
        self.y += displacement_y
