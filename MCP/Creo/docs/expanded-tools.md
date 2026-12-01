# Creo MCP 0.8.0 新增工具

本版本新增 76 个公开入口。各入口随对应后端能力启用。用 `creo_session_capabilities` 查看实际连接公开的清单。

已有的 `creo_build_submit` 增加了椭圆、样条、NURBS、构造线、显式尺寸和约束，以及沉头、通孔、孔表螺纹。
已有的 `creo_build_reference_index` 增加尺寸引用查询，`creo_exchange_model` 增加 VRML 与 Creo View 导出。
已有的跨系统打开和 STEP 导出可请求下载缺少的 Windchill CAD 文件。

## 草图、特征、孔和曲面

| MCP 工具 | 用途说明 |
|---|---|
| `creo_sketch_center_live_rectangle` | Add horizontal and vertical symmetry to the active editable sketch rectangle. |
| `creo_sketch_dimension_live_clearances` | Project four referenced edges and drive their clearances to the active rectangle. |
| `creo_sketch_replace_curves` | Replace the geometry in a managed sketch while preserving its feature ID. |
| `creo_feature_group_range` | Group a contiguous range of native features in the saved model. |
| `creo_feature_move_in_tree` | Move managed features before or after an explicit feature anchor. |
| `creo_feature_remove_parameter` | Remove a parameter from one exact named feature. |
| `creo_feature_reposition_copy` | Change the translation and rotation of an existing copied geometry feature. |
| `creo_feature_write_parameter` | Set a parameter on one exact named feature and verify its value. |
| `creo_surface_blend_sections` | Create an open quilt through ordered sketch or curve sections and optional guides. |
| `creo_surface_fill_boundary` | Fill one closed, non-planar chain of existing curves or edges. |
| `creo_surface_review_seams` | Measure area, seam continuity, gaps and open edges of one or more quilts. |
| `creo_surface_round_join` | Round the shared edge between two faces belonging to one quilt. |
| `creo_surface_sample_curvature` | Measure one or two quilt faces and check tangency across their shared edge. |
| `creo_airfoil_add_section` | Create a native symmetric airfoil section. Specify its chord and thickness ratio. |
| `creo_airfoil_build_blade` | Create a native blade through ordered symmetric sections with independent chord and twist. |
| `creo_airfoil_update_section` | Change an existing symmetric airfoil section while retaining its feature. |

## 钣金、骨架与改型

| MCP 工具 | 用途说明 |
|---|---|
| `creo_sheet_create_planar_base` | Create a dimensioned rectangular sheet-metal base wall with a chosen material side. |
| `creo_sheet_drive_from_layout` | Link two planar sheet-wall sketch dimensions to a standard assembly skeleton. Checks associativity before saving and recycles earlier saved versions of the affected models. |
| `creo_sheet_flip_base_wall` | Move a checked planar sheet wall to the positive side of its sketch plane, then recycle earlier saved versions of the affected models. |
| `creo_sheet_resize_planar_base` | Drive the two native sketch dimensions of an existing rectangular base wall. |
| `creo_skeleton_extend_face_outline` | Create a centered solid feature offset from a checked skeleton face outline and recycle earlier saved versions of the affected models. |
| `creo_variant_apply_plan` | Apply guarded size and occurrence changes, regenerate and verify all targets. |
| `creo_variant_review_plan` | Check exact expected values for a multi-model redesign before making any changes. |

## 原生作业和装配

| MCP 工具 | 用途说明 |
|---|---|
| `creo_inspect_native_connection` | Probe whether the native modeling connection can attach to the running Creo session. |
| `creo_build_deliver_export` | Copy a verified native export, or package a complete assembly as a new ZIP file. |
| `creo_build_export_native_result` | Export a saved managed model, including STL or a complete assembly bundle. |
| `creo_assembly_capture_layout` | Capture a paginated snapshot of an open assembly's occurrences and constraints. |
| `creo_assembly_color_components` | Preview or apply RGB component colors by explicit group without editing source parts. |
| `creo_assembly_insert_batch` | Insert ordered saved component snapshots in one verified native assembly job. |
| `creo_assembly_rebuild_layout` | Recreate a captured assembly layout using explicit component and geometry mappings. |
| `creo_assembly_remove_occurrence` | Remove one managed assembly occurrence while preserving its source file. |
| `creo_assembly_update_constraints` | Replace a managed occurrence's placement constraints and verify the saved assembly. |

## 工程图

| MCP 工具 | 用途说明 |
|---|---|
| `creo_drawing_attach_saved_model` | Attach a saved model snapshot to a managed drawing. |
| `creo_drawing_build_table` | Create an editable native drawing table with explicit cell content and sizes. |
| `creo_drawing_edit_table_cell` | Update a cell in an existing managed drawing table. |
| `creo_drawing_place_native_view` | Place a general model view in a managed drawing. |
| `creo_drawing_project_native_view` | Project a managed drawing view onto its parent's sheet. |
| `creo_drawing_remove_item` | Remove an explicit native drawing view, note, table or displayed dimension. |
| `creo_drawing_remove_sheet` | Delete a sheet and confirm the drawing lost exactly one sheet. |
| `creo_drawing_remove_view` | Delete an exact view. Optionally include its dependent child views. |
| `creo_drawing_show_model_dimension` | Display an existing driving model dimension on one managed drawing view. |
| `creo_drawing_start_native` | Create a managed native Creo drawing for a saved part or sheet-metal snapshot. |
| `creo_drawing_unlink_model` | Remove one model association from the drawing and verify its absence. |

## 模型窗口、图层、尺寸和注释

| MCP 工具 | 用途说明 |
|---|---|
| `creo_document_capture_orientation` | Save the displayed orientation under an explicit model view name. |
| `creo_document_close_window` | Close the display window for one exact Creo model. |
| `creo_document_create_editable_copy` | Create a managed working copy from a reviewed native source file. |
| `creo_document_exploded_views` | List the named exploded states of a loaded assembly. |
| `creo_document_refresh_view` | Refit and refresh the window for one exact model. |
| `creo_document_rename` | Rename the exact loaded Creo model and verify the new identity. |
| `creo_document_repaint_view` | Repaint the display of one exact Creo model. |
| `creo_document_review_copy_source` | Inspect an existing model file before creating a separate managed copy. |
| `creo_document_review_editable_copy` | Read a working-copy job and retrieve the model key for later edits. |
| `creo_document_unload` | Erase one exact model from Creo memory and verify its absence. Disk files remain. |
| `creo_layer_remove` | Remove one exact layer from a named model. |
| `creo_layer_set_visibility` | Show or hide one named layer on an exact model. |
| `creo_dimension_duplicate` | Copy one named dimension using Creo's dimension copy interface. |
| `creo_dimension_pick_in_window` | Wait for dimension selection in the named model's active Creo window. |
| `creo_dimension_set_display_text` | Set the display text of a named Creo dimension. |
| `creo_parameter_duplicate` | Copy one model parameter to a distinct explicit destination and read it back. |
| `creo_parameter_remove` | Remove an exact model parameter and verify its absence. |
| `creo_annotation_duplicate_note` | Copy one named note between explicit model targets. |
| `creo_annotation_remove_note` | Remove an exact note and verify its absence. |

## 交换、族表及会话

| MCP 工具 | 用途说明 |
|---|---|
| `creo_exchange_export_program` | Export the named Creo model's Pro/PROGRAM and verify the reported file. |
| `creo_exchange_import_program` | Import an explicit Pro/PROGRAM file into the matching loaded model. |
| `creo_exchange_pdf_3d` | Export a 3D PDF from the named Creo model and verify the output. |
| `creo_exchange_plot` | Create a Creo plot file using a selected plot driver. |
| `creo_family_materialize_variant` | Generate or retrieve the file for a named family instance. |
| `creo_family_remove_table` | Delete a generic's family table after checking its complete instance list. |
| `creo_family_replace_occurrence` | Replace a specific occurrence with another instance of its generic. |
| `creo_session_run_mapkey` | Send an explicit Creo Mapkey to the UI after checking the active model. |

## Windchill 与工作区

| MCP 工具 | 用途说明 |
|---|---|
| `creo_plm_export_creo_pdf` | Resolve a compatible Windchill drawing and export its native Creo sheets to PDF. |
| `creo_plm_list_cad_drawings` | List compatible drawings associated with a specific Windchill CAD document. |
| `creo_plm_stage_cad_content` | Download a CAD document's directly available primary Creo file to a new local path. |
| `creo_workspace_delete` | Delete the exact named Windchill workspace and verify its absence. |
| `creo_workspace_empty` | Empty the active workspace after checking the complete expected file list. |
| `creo_workspace_remove_files` | Remove explicit files from the named Windchill workspace. |
