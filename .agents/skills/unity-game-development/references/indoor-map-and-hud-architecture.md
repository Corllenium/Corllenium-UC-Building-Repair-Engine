# Indoor Navigation, Map Systems & Game HUD Architecture

## 1. Dual-Layer Navigation State Architecture
Indoor wayfinding and navigation systems require a strict separation between **Planning Mode** (map exploration, destination lookup, route inspection) and **Live Guidance Mode** (in-world navigation, minimal HUD):

```
+-------------------------------------------------------------+
| UI State Machine: NavigationUIStateController               |
+-------------------------------------------------------------+
               |                               |
               v                               v
    [ Planning / Map Overlay ]      [ Live Navigation HUD ]
       (Full-Screen Takeover)           (Gameplay In-World)
    - Full-bleed orthographic       - Minimal persistent HUD
    - Multi-floor elevation rail    - In-world path ribbon
    - Room & facility search        - Contextual vertical stack
    - Route step review             - Arrival detection
```

### Invariants:
1. **Never reset routing state on view switches:** Switching between 2D top-down plan and 3D isometric cutaway MUST change only the camera projection and layer visibility; the active origin, destination, resolved graph segments, and player coordinates stay synchronized.
2. **Contextual floor geometry slicing:** In 3D floor inspection, slice or hide geometry for storeys *above* the active floor to prevent camera occlusion, while keeping storeys *below* as subdued/ghosted context slabs.

---

## 2. Modal Input Gating & Mobile Touch Leaks (Critical Pitfall)

### The Defect:
Mobile on-screen touch controls (virtual sticks, D-pads, action buttons) frequently evaluate only device presence (`Touchscreen.current != null` or `forceOn` test flags) in isolated scripts (`MobileControlsGate`). When full-screen modal overlays (interactive maps, menus, inventory dialogs) open, the virtual sticks remain visible and intercept clicks or obscure UI buttons underneath.

### The Fix:
Always bind mobile touch control visibility to the modal UI state manager:
```csharp
// MobileControlsGate or InputOverlayController
public void UpdateVisibility(bool isModalOpen)
{
    bool touchActive = forceOn || Touchscreen.current != null;
    // Hide touch joystick whenever a full-screen takeover or modal overlay is open
    gameObject.SetActive(touchActive && !isModalOpen);
}
```
In full-screen overlays (`MapOverlayController`), trigger modal change events on `Open()` and `Close()` to ensure HUD canvas groups and touch sticks toggle cleanly.

---

## 3. Floor Selection: Vertical Elevation Rail vs Grid Selectors
Avoid dense rectangular button grids (e.g. 3×4 grids) for floor selection. They waste horizontal screen estate and fail to communicate spatial elevation.

### Recommended Pattern: Vertical Elevation Rail
Place a vertical pill rail on the viewport edge (left or right):
* **Top-to-Bottom ordering:** Matches physical building floors (`RF`, `9F`, `8F` ... `GF`, `1B`, `2B`).
* **State Badges:**
  * Active View Storey: Filled accent color (e.g. `#40BE60`).
  * Player Location ("You Are Here"): Accent dot or beacon indicator.
  * Destination Storey: Contrasting destination pin (e.g. `#E24A3B`).
  * Route Connector Path: Illuminated vertical line connecting start and target storeys through the rail.

---

## 4. Floor Plan Legibility & LOD Labeling

1. **Vector/Region Highlights over Bounding Boxes:** Render actual room polygons and wall outlines (using SVG/Sprite meshes or `UIPolyline`) rather than rectangular bounding boxes.
2. **LOD Text Scaling:** Room numbers and labels (e.g. `C401`, `Restroom`) should scale alpha with camera orthographic zoom:
   * **Zoomed Out (Building View):** Display only major department tags or facilities.
   * **Zoomed In (Corridor View):** Fade in individual room codes and door markers.
3. **High-Contrast Route Ribbon:** Use flowing animated dashes or glowing polylines along graph edges to guide the eye from origin to vertical transitions (stairs/elevators).

---

## 5. Style Authority (`UcHudStyle`) Pattern
Consolidate UI styling into a single static class with partial extensions:
* **Central Token Management:** Define all colors (e.g. `Chrome`, `PanelSolid`, `GreenBright`, `DestinationRed`), typography sizes, and 9-slice frame borders in one place.
* **Canvas Reference Resolution:** Lock canvas scalers to a fixed readable reference resolution (e.g. 1600×900) so UI elements maintain consistent proportion and legibility across mobile devices and desktop monitors.

---

## 6. Hybrid 3-Layer Map Rendering (Color-Coded 3D Texture + UV Mask + Vector Path)
Rendering thousands of individual 3D room, furniture, and wall meshes inside an in-game map camera degrades mobile frame rates and produces muddy visual contrast. Use a high-performance 3-layer hybrid pipeline:

```
+---------------------------------------------------------------------------------------+
| LAYER 3: Runtime Vector Overlay (UIPolyline glowing ribbon, animated chevrons, pins) |
+---------------------------------------------------------------------------------------+
| LAYER 2: Interactive Room Hit-Mask (UV bounding polygons from FloorPlanLibrary)      |
+---------------------------------------------------------------------------------------+
| LAYER 1: Pre-Baked 3D Texture (Clean Architectural Clay or Semantic Color-Coded 3D)  |
+---------------------------------------------------------------------------------------+
```

1. **Layer 1 (Visual Base):** Load pre-rendered high-res 3D architectural floor plans (both uncolored realistic clay and semantic color-coded zone images, e.g. from `06_COLORING_FLOOR_PLANS/01_BY_BUILDING/<BLDG>/02_3D_STYLE_FLOOR_PLANS/`) as `Texture2D`s via `FloorPlanView` (`RawImage`) or projected onto a single slab quad in `MapSlabView`. Support switching between the 4 generated pipeline styles (`ThreeDColored` default, `ThreeDClean`, `TwoDColored`, `TwoDClean`) via `FloorPlanLibrary.PresentationStyle`.
2. **Layer 2 (Dual-Mask Interaction — 3D Model vs. 2D/3D Reference Sheet):** Because 3D building meshes often have shifted walls compared to 2D architectural sheets, bind **two separate room ID masks** per floor in `FloorPlanLibrary.FloorPlan`:
   * `modelIdMap` (`ModelMaskFor` / `ModelRoomIndexAt`): Node 16 watershed mask locked to the 3D model's SVG walls (`<LVL>-plan.svg`) for the 3D floor slab (`MapSlabView`).
   * `previewIdMap` (`PreviewMaskFor` / `PreviewRoomIndexAt`) + `MapReferenceRegions` contours: Node 15 watershed mask locked to the upright 2D/3D reference floor plan walls for the reference card (`FloorPlanView`).
   * Normalize ground-floor naming aliases (`"1F"` in scene `FloorManager` vs `"GF"` in pipeline assets) via `FloorPlanLibrary.SameLevel(a, b)` across all directory, room lookup, and region calibration queries.
3. **Layer 3 (Pathfinding & Dynamic Plan Rooms):**
   * When dynamically instantiating a `RoomPoi` for a clicked floorplan room (`PlanRoomPoi`), fall back to the floor surface world position if `NavMesh.SamplePosition` fails on unbaked floors, and immediately call `CampusNavGraph.Invalidate()` so the 30-second graph cache rebuilds with the new destination node.
   * For walled-in plan rooms or floors without `FacilityMarker` graph nodes, route via the nearest reachable node on the destination floor (or the floor's stairs/elevator entry anchor) and complete the final floor leg so the route ribbon and destination pin always render.
   * On URP Unlit route materials (`NavChevron.mat`), sync `_BaseMap`, `_BaseColor`, and `_BaseMap_ST` alongside `mainTextureOffset` in `Update()` so directional chevrons scroll reliably.
   * When editing methods extracted by standalone PowerShell Roslyn tests (`Tools/tests/CSharp/*.ps1`, such as `EnsureObjects()`, `PreviewPlannedCorners()`, `BindPresentation()`), keep the extracted method body restricted to members present on the test file's mock stubs and place URP shader property updates in non-extracted methods (`Update()`).

---

## 7. Multi-State UI/UX Showcase Standard (The 6-Panel Feature Grid)
When designing, prototyping, or reviewing wayfinding UI overhauls, never rely on a single static composite screenshot. A complete wayfinding specification requires a multi-panel feature state showcase (typically a 2×3 grid) displaying distinct interactive states:
* **Panel 1 — Clean Neutral Architectural View:** Uncolored base ground (concrete, wood, structural geometry) without category filters.
* **Panel 2 — Color-Coded Zone Filter View:** Active category filter highlighting functional zones in semantic colors (Blue=Classrooms, Orange=Labs, Green=Offices).
* **Panel 3 — Active Pathfinding Route:** Glowing pathfinding ribbon with directional chevrons connecting player origin to destination pin.
* **Panel 4 — Interactive Room Inspection Modal:** Floating glassmorphic card anchored to a selected room showing photo, capacity, schedule, amenities, and 'Navigate Here' CTA.
* **Panel 5 — Vertical Transition & Connector Modal:** Floating 3D cutaway showing staircase/elevator multi-floor transition stack (e.g. 3F to 4F) or cross-building bridge link.
* **Panel 6 — Search Autocomplete & Quick Directory:** Active search overlay with recent history, category badges, and instant filtered destination results.

