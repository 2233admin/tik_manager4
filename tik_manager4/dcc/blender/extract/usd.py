"""Extract USD scene."""

import bpy

from tik_manager4.dcc.extract_core import ExtractCore
from tik_manager4.dcc.blender import utils


class Usd(ExtractCore):
    """Extract USD scene"""

    nice_name = "USD Scene"
    optional = False
    color = (71, 143, 203)

    def __init__(self):
        _ranges = utils.get_ranges()
        # these are the exposed settings in the UI
        exposed_settings = {
            "Animation": {
                "start_frame": {
                    "display_name": "Start Frame",
                    "type": "integer",
                    "value": _ranges[0],
                },
                "end_frame": {
                    "display_name": "End Frame",
                    "type": "integer",
                    "value": _ranges[3],
                }
            },
            "Fx": {
                "start_frame": {
                    "display_name": "Start Frame",
                    "type": "integer",
                    "value": _ranges[0],
                },
                "end_frame": {
                    "display_name": "End Frame",
                    "type": "integer",
                    "value": _ranges[3],
                }
            },
            "Layout": {
                "start_frame": {
                    "display_name": "Start Frame",
                    "type": "integer",
                    "value": _ranges[0],
                },
                "end_frame": {
                    "display_name": "End Frame",
                    "type": "integer",
                    "value": _ranges[3],
                }
            },
            "Lighting": {
                "start_frame": {
                    "display_name": "Start Frame",
                    "type": "integer",
                    "value": _ranges[0],
                },
                "end_frame": {
                    "display_name": "End Frame",
                    "type": "integer",
                    "value": _ranges[3],
                }
            },
        }
        super(Usd, self).__init__(exposed_settings=exposed_settings)

        self.extension = ".usd"

        # Category names must match to the ones in category_definitions.json (case sensitive)
        self.category_functions = {
            "Model": self._extract_model,
            "Animation": self._extract_animation,
            "Fx": self._extract_fx,
            "Layout": self._extract_layout,
            "Lighting": self._extract_lighting,
        }

    def _extract_model(self):
        """Extract method for model category"""
        file_path = self.resolve_output()
        with bpy.context.temp_override(**utils.get_override_context()):
            bpy.ops.wm.usd_export(**utils.get_usd_export_kwargs(file_path))

    def _extract_animation(self):
        self._export_range("Animation")

    def _extract_layout(self):
        self._export_range("Layout")

    def _extract_fx(self):
        self._export_range("Fx")

    def _extract_lighting(self):
        self._export_range("Lighting")

    def _export_range(self, category):
        settings = self.settings[category]
        original = utils.get_ranges()
        try:
            utils.set_ranges([settings.get("start_frame"), settings.get("end_frame")])
            with bpy.context.temp_override(**utils.get_override_context()):
                kwargs = utils.get_usd_export_kwargs(self.resolve_output(), animation=True)
                if "FINISHED" not in bpy.ops.wm.usd_export(**kwargs):
                    raise RuntimeError("USD export cancelled")
        finally:
            utils.set_ranges(original)

    def _extract_default(self):
        """Extract for any non-specified category."""
        with bpy.context.temp_override(**utils.get_override_context()):
            bpy.ops.wm.usd_export(filepath=self.resolve_output())
