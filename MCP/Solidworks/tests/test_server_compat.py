from __future__ import annotations

import asyncio
import unittest

from solidworks_mcp.server import mcp


class ServerCompatibilityTests(unittest.TestCase):
    def test_high_level_server_registers_tools(self) -> None:
        tools = asyncio.run(mcp.list_tools())
        by_name = {tool.name: tool for tool in tools}
        names = set(by_name)

        self.assertTrue(
            {
                "solidworks_health_check",
                "solidworks_connect",
                "solidworks_list_documents",
                "solidworks_activate_document",
                "solidworks_get_bounding_box",
                "solidworks_get_mass_properties",
                "solidworks_rebuild_diagnostics",
                "solidworks_capture_view",
                "solidworks_list_configurations",
                "solidworks_activate_configuration",
                "solidworks_create_configuration",
                "solidworks_get_custom_properties",
                "solidworks_set_custom_properties",
                "solidworks_list_material_databases",
                "solidworks_get_material",
                "solidworks_assign_material",
                "solidworks_lookup_api",
                "solidworks_create_assembly",
                "solidworks_inspect_assembly",
                "solidworks_list_mates",
                "solidworks_list_component_faces",
                "solidworks_insert_component",
                "solidworks_set_component_state",
                "solidworks_add_mate",
                "solidworks_check_interference",
                "solidworks_set_document_units",
                "solidworks_list_equations",
                "solidworks_set_global_variables",
                "solidworks_add_shell",
                "solidworks_set_visual_properties",
                "solidworks_list_motion_studies",
                "solidworks_create_motion_study",
                "solidworks_add_distance_motor",
                "solidworks_bind_document",
                "solidworks_operation_result",
                "solidworks_review_feature_graph",
            }.issubset(names)
        )
        for name in ("solidworks_add_mate", "solidworks_insert_component", "solidworks_add_distance_motor"):
            self.assertIn("document_token", by_name[name].inputSchema["properties"])


if __name__ == "__main__":
    unittest.main()
