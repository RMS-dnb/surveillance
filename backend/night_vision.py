# backend/night_vision.py
import cv2
import numpy as np


class NightVision:
    """
    Simulates night vision by:
    1. Converting to grayscale
    2. Boosting contrast with CLAHE
    3. Reducing noise
    4. Applying green phosphor tint
    """

    def __init__(self):
        # CLAHE = Contrast Limited Adaptive Histogram Equalization
        # This is what makes dark areas visible
        # clipLimit = how much to boost (higher = brighter but more noise)
        # tileGridSize = how many regions to process separately
        self.clahe = cv2.createCLAHE(
            clipLimit=3.0,
            tileGridSize=(8, 8)
        )

        # Noise reduction kernel
        self.blur_kernel = (3, 3)

    def process(self, frame: np.ndarray) -> np.ndarray:
        """
        Convert a normal frame to night vision effect.
        Returns a BGR frame (same format as input).
        """

        # ── Step 1: Convert to grayscale ──
        # We discard color info since NV cameras don't capture color
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # ── Step 2: Boost contrast with CLAHE ──
        # This makes dark areas much more visible
        # Works region by region so dark corners get boosted
        # without blowing out bright areas
        enhanced = self.clahe.apply(gray)

        # ── Step 3: Reduce noise ──
        # Boosting contrast also boosts noise, so we smooth it
        denoised = cv2.GaussianBlur(enhanced, self.blur_kernel, 0)

        # ── Step 4: Apply green phosphor tint ──
        # Classic night vision is green because early
        # phosphor screens glowed green
        # We create a 3-channel image with only the green channel filled
        nv_frame = np.zeros_like(frame)  # black BGR image same size
        nv_frame[:, :, 1] = denoised    # channel 1 = Green in BGR

        # ── Step 5: Add subtle scanlines (optional, looks more realistic) ──
        nv_frame = self._add_scanlines(nv_frame)

        # ── Step 6: Add slight vignette (dark edges, bright center) ──
        nv_frame = self._add_vignette(nv_frame)

        return nv_frame

    def _add_scanlines(self, frame: np.ndarray) -> np.ndarray:
        """Add faint horizontal lines like a real NV display."""
        result = frame.copy()
        # Every other row gets slightly dimmed
        result[::2, :] = (result[::2, :] * 0.85).astype(np.uint8)
        return result

    def _add_vignette(self, frame: np.ndarray) -> np.ndarray:
        """Darken the edges, keep center bright — like a lens."""
        h, w = frame.shape[:2]

        # Create a gradient mask that's bright in center, dark at edges
        # Uses two 1D gaussians multiplied together
        sigma_x = w * 0.5
        sigma_y = h * 0.5

        x = np.arange(w) - w / 2
        y = np.arange(h) - h / 2

        gauss_x = np.exp(-x**2 / (2 * sigma_x**2))
        gauss_y = np.exp(-y**2 / (2 * sigma_y**2))

        # Outer product gives us 2D mask
        mask = np.outer(gauss_y, gauss_x)

        # Normalize to 0.4 → 1.0 range
        # (0.4 means edges are 40% brightness, not completely black)
        mask = 0.4 + 0.6 * mask
        mask = mask.astype(np.float32)

        # Apply to all 3 channels
        result = frame.astype(np.float32)
        result[:, :, 0] *= mask
        result[:, :, 1] *= mask
        result[:, :, 2] *= mask

        return np.clip(result, 0, 255).astype(np.uint8)