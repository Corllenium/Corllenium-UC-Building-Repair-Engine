import bpy
import bmesh
from mathutils import Vector, Color
import math

bl_info = {
    "name": "UC Model Inspector",
    "author": "UC Model Fixer / Hermes",
    "version": (1, 0),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > UC Inspector",
    "description": "Diagnostic visual overlay for architectural mesh fixing (Image 3 UC Model Fixer parity)",
    "category": "3D View",
}

# ------------------------------------------------------------------------
# Diagnostic Analysis Function
# ------------------------------------------------------------------------
def analyze_and_bake_diagnostics(obj):
    if not obj or obj.type != 'MESH':
        return False
        
    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    
    # 1. Ensure Color Attribute exists
    attr_name = "UC_Diagnostic"
    attr = mesh.color_attributes.get(attr_name)
    if not attr:
        attr = mesh.color_attributes.new(name=attr_name, type='FLOAT_COLOR', domain='FACE')
        
    face_colors = [(0.82, 0.82, 0.82, 1.0)] * len(bm.faces)
    
    # Detect Coplanar Gridlines & Soft Creases
    for e in bm.edges:
        if len(e.link_faces) == 2:
            f1, f2 = e.link_faces[0], e.link_faces[1]
            n1 = f1.normal
            n2 = f2.normal
            dot = max(-1.0, min(1.0, n1.dot(n2)))
            angle_deg = math.degrees(math.acos(dot))
            
            # Soft crease (1 deg to 5 deg)
            if 0.8 <= angle_deg <= 5.2:
                face_colors[f1.index] = (0.75, 0.15, 0.85, 1.0) # Purple
                face_colors[f2.index] = (0.75, 0.15, 0.85, 1.0)
                e.smooth = False
            elif angle_deg < 0.5:
                # Coplanar edge (potential gridline)
                p1 = f1.verts[0].co
                p2 = f2.verts[0].co
                d1 = -n1.dot(p1)
                d2 = -n2.dot(p2)
                if abs(d1 - d2) < 0.005:
                    if f1.material_index == f2.material_index:
                        # Dividing pline
                        if face_colors[f1.index][0] == 0.82:
                            face_colors[f1.index] = (0.15, 0.45, 0.95, 1.0) # Blue
            elif angle_deg > 5.0:
                e.smooth = False
        elif len(e.link_faces) > 2:
            # T-junction: internal wall meeting slab
            for f in e.link_faces:
                if abs(f.normal.z) < 0.3:
                    face_colors[f.index] = (0.95, 0.15, 0.15, 1.0) # Red
                    
    # Detect Zero-Distance Opposing Faces (Inside trapped sandwich)
    plane_map = {}
    for f in bm.faces:
        n = f.normal
        if n.length > 0.5:
            rn = (round(n.x, 2), round(n.y, 2), round(n.z, 2))
            p0 = f.verts[0].co
            d = round(-n.dot(p0), 2)
            k = (abs(rn[0]), abs(rn[1]), abs(rn[2]), abs(d))
            if k not in plane_map:
                plane_map[k] = []
            plane_map[k].append(f)
            
    for k, pfaces in plane_map.items():
        if len(pfaces) > 1:
            has_pos = any(f.normal.x + f.normal.y + f.normal.z > 0.1 for f in pfaces)
            has_neg = any(f.normal.x + f.normal.y + f.normal.z < -0.1 for f in pfaces)
            if has_pos and has_neg:
                for f in pfaces:
                    if abs(f.normal.z) < 0.2:
                        face_colors[f.index] = (0.95, 0.15, 0.15, 1.0) # Red (hidden inside face)

    # Assign colors to attribute
    for idx, col in enumerate(face_colors):
        attr.data[idx].color = col

    bm.to_mesh(mesh)
    mesh.update()
    bm.free()
    return True

# ------------------------------------------------------------------------
# Property Group for UI toggles
# ------------------------------------------------------------------------
class UCInspectorSettings(bpy.types.PropertyGroup):
    def update_overlays(self, context):
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                for space in area.spaces:
                    if space.type == 'VIEW_3D':
                        space.overlay.show_wireframes = self.show_triangle_edges or self.show_region_outlines
                        if self.show_triangle_edges:
                            space.overlay.wireframe_threshold = 1.0
                            space.overlay.wireframe_opacity = 0.8
                        elif self.show_region_outlines:
                            space.overlay.wireframe_threshold = 0.05
                            space.overlay.wireframe_opacity = 1.0
                            
                        space.overlay.show_edge_sharp = self.show_soft_creases or self.show_region_outlines
                        
                        if self.show_hidden_faces or self.show_gridlines or self.show_soft_creases:
                            space.shading.color_type = 'VERTEX'
                        else:
                            space.shading.color_type = 'MATERIAL'
                            
                        space.overlay.show_face_orientation = self.show_face_orientation
                        space.shading.show_backface_culling = self.show_one_sided_diagnostic
                        space.shading.show_xray = self.show_xray_mode
                        if self.show_xray_mode:
                            space.shading.xray_alpha = 0.5

    show_triangle_edges: bpy.props.BoolProperty(
        name="All Triangle Edges",
        description="Display full wireframe with all triangle diagonals (Gray)",
        default=True,
        update=update_overlays
    )
    
    show_region_outlines: bpy.props.BoolProperty(
        name="Region Outlines",
        description="Display perimeter boundaries of planar regions only (Black)",
        default=False,
        update=update_overlays
    )
    
    show_gridlines: bpy.props.BoolProperty(
        name="Gridlines / Plines",
        description="Highlight coplanar slicing lines where hidden walls meet surfaces (Blue)",
        default=True,
        update=update_overlays
    )
    
    show_soft_creases: bpy.props.BoolProperty(
        name="Soft Creases (1-5°)",
        description="Highlight gentle creases and slope transitions (Purple)",
        default=False,
        update=update_overlays
    )
    
    show_hidden_faces: bpy.props.BoolProperty(
        name="X-Ray: Hidden Inside Faces",
        description="Highlight occluded interior partition faces (Red)",
        default=True,
        update=update_overlays
    )
    
    show_one_sided_diagnostic: bpy.props.BoolProperty(
        name="One-Sided (Diagnostic)",
        description="Toggle backface culling to test normal orientation and find holes",
        default=False,
        update=update_overlays
    )
    
    show_face_orientation: bpy.props.BoolProperty(
        name="Face Orientation (Normals)",
        description="Blue = Outward facing, Red = Inward / Reversed facing",
        default=False,
        update=update_overlays
    )
    
    show_xray_mode: bpy.props.BoolProperty(
        name="Viewport X-Ray Mode",
        description="Make surface semi-transparent to see internal structures",
        default=False,
        update=update_overlays
    )

# ------------------------------------------------------------------------
# Operators
# ------------------------------------------------------------------------
class UC_OT_BakeDiagnostics(bpy.types.Operator):
    bl_idname = "uc.bake_diagnostics"
    bl_label = "Analyze & Recalculate Overlays"
    bl_description = "Scan active mesh topology and bake diagnostic color tags (Blue=Gridlines, Red=Inside, Purple=Creases)"
    
    def execute(self, context):
        obj = context.active_object
        if not obj or obj.type != 'MESH':
            self.report({'WARNING'}, "Please select a mesh object first!")
            return {'CANCELLED'}
            
        success = analyze_and_bake_diagnostics(obj)
        if success:
            context.scene.uc_inspector.update_overlays(context)
            self.report({'INFO'}, f"Diagnostics baked on {obj.name}")
            return {'FINISHED'}
        else:
            self.report({'ERROR'}, "Failed to bake diagnostics")
            return {'CANCELLED'}

class UC_OT_ResetShading(bpy.types.Operator):
    bl_idname = "uc.reset_shading"
    bl_label = "Reset to Normal Shading"
    bl_description = "Turn off diagnostic overlays and return to standard material view"
    
    def execute(self, context):
        sc = context.scene.uc_inspector
        sc.show_triangle_edges = False
        sc.show_region_outlines = False
        sc.show_gridlines = False
        sc.show_soft_creases = False
        sc.show_hidden_faces = False
        sc.show_one_sided_diagnostic = False
        sc.show_face_orientation = False
        sc.show_xray_mode = False
        
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                for space in area.spaces:
                    if space.type == 'VIEW_3D':
                        space.overlay.show_wireframes = False
                        space.overlay.show_face_orientation = False
                        space.shading.color_type = 'MATERIAL'
                        space.shading.show_backface_culling = False
                        space.shading.show_xray = False
                        
        self.report({'INFO'}, "Shading reset to standard materials.")
        return {'FINISHED'}

# ------------------------------------------------------------------------
# UI Panel in 3D Viewport N-Panel
# ------------------------------------------------------------------------
class UC_PT_InspectorPanel(bpy.types.Panel):
    bl_label = "UC Model Fixer Inspector"
    bl_idname = "UC_PT_inspector_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "UC Inspector"

    def draw(self, context):
        layout = self.layout
        sc = context.scene.uc_inspector
        obj = context.active_object

        # Object Header
        box = layout.box()
        row = box.row(align=True)
        if obj and obj.type == 'MESH':
            row.label(text=f"Target: {obj.name}", icon='MESH_DATA')
            row = box.row()
            row.label(text=f"Faces: {len(obj.data.polygons):,} | Verts: {len(obj.data.vertices):,}", icon='INFO')
        else:
            row.label(text="No Mesh Selected", icon='ERROR')

        # Action Buttons
        col = layout.column(align=True)
        col.operator("uc.bake_diagnostics", text="Analyze & Recalculate Overlays", icon='VIEW_ZOOM')
        col.operator("uc.reset_shading", text="Reset to Clean Materials", icon='MATERIAL')

        layout.separator()
        layout.label(text="Diagnostic Filter Toggles (Image 3 Parity):", icon='OVERLAY')
        
        box = layout.box()
        row = box.row()
        row.prop(sc, "show_gridlines", text="Gridlines (Blue plines)")
        
        row = box.row()
        row.prop(sc, "show_hidden_faces", text="X-Ray: Hidden Inside (Red)")
        
        row = box.row()
        row.prop(sc, "show_soft_creases", text="Soft Creases 1-5° (Purple)")
        
        row = box.row()
        row.prop(sc, "show_region_outlines", text="Region Outlines (Black)")
        
        row = box.row()
        row.prop(sc, "show_triangle_edges", text="All Triangle Edges (Gray)")

        layout.separator()
        layout.label(text="Diagnostic Shading / Normals:", icon='SHADING_SOLID')
        
        box2 = layout.box()
        row = box2.row()
        row.prop(sc, "show_one_sided_diagnostic", text="One-Sided (Backface Cull)")
        
        row = box2.row()
        row.prop(sc, "show_face_orientation", text="Face Orientation (Normals)")
        
        row = box2.row()
        row.prop(sc, "show_xray_mode", text="Viewport X-Ray (Translucent)")

# ------------------------------------------------------------------------
# Registration
# ------------------------------------------------------------------------
classes = (
    UCInspectorSettings,
    UC_OT_BakeDiagnostics,
    UC_OT_ResetShading,
    UC_PT_InspectorPanel,
)

def register():
    for cls in classes:
        try:
            bpy.utils.register_class(cls)
        except Exception:
            pass
    bpy.types.Scene.uc_inspector = bpy.props.PointerProperty(type=UCInspectorSettings)
    print("UC Model Inspector Add-on Registered!")

def unregister():
    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception:
            pass
    if hasattr(bpy.types.Scene, "uc_inspector"):
        del bpy.types.Scene.uc_inspector
    print("UC Model Inspector Add-on Unregistered!")

if __name__ == "__main__":
    register()
