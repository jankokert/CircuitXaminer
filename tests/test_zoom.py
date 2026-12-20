"""Zoom-Grenzen der Zeichenfläche: max. hinein 1 Raster, max. heraus halbe eingepasste Größe."""
import schematic_view as sv


def test_zoom_grenzen():
    lo, hi = sv.zoom_limits(1000, 600, 2000, 1000, px_per_grid=9.0)
    assert abs(lo - min(1000 / 2000, 600 / 1000) * sv.ZOOM_MIN_FIT) < 1e-9   # Plan füllt halbe Breite
    assert abs(hi - 600 / (sv.ZOOM_MAX_GRID_SPAN * 9.0)) < 1e-9          # 1 Raster auf kürzerer Kante
    assert sv.zoom_limits(0, 600, 2000, 1000, 9.0) is None
