"""Project the A1's build surface and printed geometry into a camera frame."""

from dataclasses import dataclass

import cv2
import numpy as np

from backend.app.custom.plotter.vision import PLATE_MM, PlateTracker

# The plate corners stay in build coordinates even when the bed moves.
_CORNERS = np.array([[0, 0], [PLATE_MM, 0], [PLATE_MM, PLATE_MM], [0, PLATE_MM]])
_STEPS = np.arange(16)[None, :, None] / 16
_PERIMETER = (_CORNERS[:, None, :] + _STEPS * (np.roll(_CORNERS, -1, axis=0) - _CORNERS)[:, None, :]).reshape(-1, 2)


@dataclass(frozen=True)
class BedProjection:
    camera: PlateTracker
    front: float
    size: tuple[int, int]

    @classmethod
    def locate(cls, camera: PlateTracker, frame: np.ndarray) -> "BedProjection | None":
        reading = camera.locate(frame)
        if not reading.get("found") or reading.get("camera_view") != "current":
            return None
        return cls(camera.active, reading["front_plane_mm"], (frame.shape[1], frame.shape[0]))

    def pixels(self, xyz: np.ndarray) -> np.ndarray:
        scale = self.camera.profile.get("plane_scale", 1.0)
        origin = np.array([self.camera.profile["usable_left"], self.front, self.camera.z])
        return self.camera.project_xyz(origin + xyz * np.array([scale, scale, 1])) * (
            np.array(self.size) / self.camera.size
        )

    def outline(self, z: float = 0.0) -> np.ndarray:
        points = np.column_stack((_PERIMETER, np.full(len(_PERIMETER), z)))
        return self.pixels(points).astype(np.float32)

    def work_area(self, height: float) -> np.ndarray:
        """Image-space envelope of the surface and the volume up to the nozzle."""
        return cv2.convexHull(np.concatenate((self.outline(), self.outline(height))))
