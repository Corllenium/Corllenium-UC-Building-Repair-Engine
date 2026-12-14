---
name: floorplan-color-sync
description: Use when syncing 2D floor plans to 3D models with colors.
---

# Floor Plan Color & Model Synchronization

## Overview

Workflow for synchronizing 2D as-built architectural drawings with 3D model floor plans. Ensures room identities and functions correctly transfer between coordinate frames, orientation remains upright and readable, and color-coded comparison sheets match user-standard palette rules.

## Core Rules & User Preferences

1. **Upright Architectural Orientation First:**
   - Architectural as-built sheets must **always remain upright** with room names, dimensions, grid bubbles, and title blocks readable.
   - Never invert (180° flip) the architectural drawing to align with the 3D model coordinate frame.
   - Instead, **rotate the 3D model plan 180°** (or apply the coordinate transform) so the model aligns with the drawing's natural reading orientation.

2. **Room Partition & Functional Scoping:**
   - In 3D models, interior walls often differ from architectural drafts (e.g., thin partition walls or cubicles might not be modeled).
   - Beware of multi-zone suites: never allow a small sub-zone (e.g., a 2 m² clinic toilet) to claim the entire parent room (e.g., an 80 m² Medical Clinic) during morphological flooding or watershed sync.
   - When room IDs conflict, verify against architectural annotations and furniture fixtures (beds, desks, counters) before assigning colors.
   - **Corridor & Circulation Continuity (Folding Door & Threshold Gaps):** Accordion/folding door lines or threshold markers on architectural drawings often cause automated segmentation algorithms to halt, leaving passages leading to connecting bridges or stairwells as unassigned (`ID 0`) white gaps. Check open passages between rooms and extend the Main Lobby / Circulation wash through them to exterior doors or bridge connections.
   - **Hollow Wall Interior Protection:** Because wireframe model ink defines only perimeter strokes, wall and column interiors may be unassigned (`ID 0`). Never flood-fill free space across a bounding box without clipping to wall contours or restricting bounds strictly between inner wall faces, or wall cavities will accidentally take room colors.
   - **Confine Enclosed Utility Rooms to Physical Walls (No Leaking):** Small utility rooms (storage, shafts, chases) frequently bleed through unmodeled doorways during watershed segmentation, creating large irregular tan/grey blobs across parent corridors. Constrain utility room fills strictly to their four bounding wall coordinates. Any leaked area outside belongs to the parent room wash (e.g. Medical Clinic green), eliminating wavy, ragged boundary cuts across open floor space.
   - **Straight Column-Line Boundaries in Open Zones (No Stepped Notches):** Where open functional zones meet without a physical wall (e.g., Main Lobby meeting Tribu Cafe), automated segmentation produces jagged diagonal or stepped notches. Always snap the color transition to a **clean, straight architectural line along the structural column grid line** connecting opposite wall corners, matching the as-built sheet.
   - **Never Draw Floating Artificial Color Blocks in Open Rooms:** If a 3D model omits partition walls for a small fixture or cubicle (such as an unmodeled clinic toilet), do NOT insert arbitrary rectangular bounding boxes or floating color patches around columns. Keep the entire room in continuous, uniform color (e.g., Medical Clinic pale green). Artificial color patches floating in open space look disjointed and unarchitectural.
   - **Exterior Ledge & Balcony Isolation:** Ledge and balcony colors (e.g., muted grey-green) must be strictly confined outside the exterior window/wall envelope and railing lines; never allow exterior fills to cross window sills into interior rooms.

3. **Palette & Render Wash Hygiene:**
   - Colors must be applied as a **pale translucent wash** under crisp wall ink lines.
   - **Walls and columns must be left white:** In architectural line art presentation, never render walls and structural columns as solid dark slabs. Fill walls/columns with white `(255, 255, 255)` and stroke wall boundaries with a crisp dark outline (`(30, 30, 30)`). This ensures structural columns and shaft cores stand out cleanly against the room color fills.
   - Use the verified sampled palette (e.g., Classroom soft blue, Clinic pale green, Consultation green, Dining warm peach, Kitchen orange, Toilet cyan, Stairs/Elevator amber, Storage tan).

4. **Numbered Room Badges & Legend Pairing:**
   - Place circular white badges with dark borders and bold numbers `(1)`, `(2)`, `(3)`... at the centroid / distance transform peak of each room.
   - Pair with a right-hand **COLOR LEGEND** column listing: `ROOM NO.`, `ROOM ON THE AS-BUILT DRAWING`, and a colored swatch box.

5. **Multi-Page Publication Document Standard:**
   - When assembling deliverables into `COMBINE PATH FLOOR PLAN/{building}_{level}_Model_Plan_color_coded.pdf`:
     - **Page 1: Standalone 3D Model Floor Plan, Color-Coded:** Model plan on left 70% with white walls, color wash, badges; color legend and notes on right 30%.
     - **Page 2: Alignment Check (Model Orientation):** Architectural drawing turned 180° beside native model plan.
     - **Page 3: Upright Synchronization:** Upright architectural drawing (readable text) beside 180°-rotated model plan.
     - Export single-page PNGs (`Page1.png`, `Page2.png`, `Page3.png`) alongside the full multi-page PDF.

6. **Dedicated Output Routing & Folder Organization:**
   - Save multi-building campus floor plan deliverables into `06_COLORING_FLOOR_PLANS/` structured as follows:
     - `01_BY_BUILDING/`: Subdirectories per building (`CHTM_BLDG`, `BRS_BLDG`, `EDS_BLDG`, `MAIN_BLDG`, `PE_BLDG`, `SCIENCE_BLDG`). Each contains:
       - `01_2D_COLOR_CODED_PLANS/`: As-built vector color-coded PDFs and cropped PNGs.
       - `02_3D_STYLE_FLOOR_PLANS/`: Clean top-down 3D architectural floor plans:
         - `UNCOLORED_REALISTIC_3D/`: Architectural clay/materials renders with depth, shadows, materials, and NO cars.
         - `COLOR_CODED_3D/`: Realistic 3D plans overlaid with functional color zoning, stall/room badges, and labels.
       - `03_PRESENTATION_SHEETS/`: Standard A3 landscape presentation boards (PNG & PDF).
       - `04_RAW_PIPELINE_DATA/`: Diagnostic masks, JSON mappings, and ink layers (e.g. `1B..RF`).
     - `02_ALL_BUILDINGS_COMPILED_BOOKS/`: Multi-page bound PDFs for entire buildings (`{building}_Building_color_coded.pdf`).
     - `03_ARCHIVE_AND_SESSIONS/`: Archive of historic pipeline runs, session logs, and legacy bundles.
     - `README.md`: Central map documenting folder layout, palette constants, and room rules.

7. **Tooling & Test Conventions:**
   - In `08-FEATURE-SYSTEM/tools/plan-align`, run the automated sync command:
     `python -m plan_align sync-sheet --building CHTM --level 4F --install`
   - Run tests using Python 3.12 unittest: `py -3.12 -m unittest tests/test_*.py` (`pytest` is not installed in the Windows environment).

8. **2D Design Floor Plans vs. 3D Model Screenshots:**
   - When requested to generate a **design floor plan** (presentation floor plan, not a SketchUp floor plan), never substitute top-down chunky 3D polygon mesh cutaways or viewport screenshots.
   - Produce a crisp 2D presentation floor plan directly from the vector as-built drawing by de-cluttering technical CAD layers while retaining architectural walls, columns, stairs, ramps, and vehicle paths.
   - Pair with translucent functional color washes, a top metadata header, a 3-card right sidebar (Color Legend, Capacity Metrics, Presentation Notes), graphic scale bar, and North arrow.
   - Always export both deliverables to `03_PRESENTATION_SHEETS/`: the full A3 presentation sheet (`{building}_{level}_Design_Floor_Plan_Presentation.png/.pdf`) and the standalone clean cropped plan (`{building}_{level}_Design_Floor_Plan_Clean.png`).

9. **Clean 3D-Style Top-Down Floor Plans (Realism & Depth Without Cars):**
   - When requested for a **3D clean 3D-style floor plan**, deliver top-down orthographic 3D architectural renders showing physical wall thickness, plaster bevels, realistic surface materials, and ambient occlusion.
   - **Render without cars on parking floors:** Always strip the `VEHICLE` layer from basements to expose raw parking bays, concrete wheel stops, elevator pit depth, ramp incline geometry, and drive aisle textures.
   - Provide two paired deliverables per floor under `02_3D_STYLE_FLOOR_PLANS/`:
     - `UNCOLORED_REALISTIC_3D/{building}_{level}_3D_Realistic_Clay.png`: Pure architectural materials, depth, and contact shadows.
     - `COLOR_CODED_3D/{building}_{level}_3D_Realistic_Color_Coded.png`: The same 3D render overlaid with functional color washes, circular room/stall badges, and zone labels.
   - Inpaint or sample background gradients to remove corner AI watermark pills ("Made with AI") so presentation boards remain spotless.

10. **Basements vs. Upper Program Floors Workflow:**
    - **Basements (4B..1B):** Open floor plates. Strip `VEHICLE` layer easily; extrude perimeter retaining walls and columns; render concrete drive aisle, recessed elevator pit, timber ramp treads, and egress stairs.
    - **Upper Floors (4F..9F, 9M, RF):** Dense program (Classrooms, Medical Clinic, Tribu Cafe, Offices, Culinary Labs, Toilets).
      - **Never strip furniture on upper floors:** Furniture layers (`Furnitures`, `A-FURN`, `fixtures`, `P-FIXT`) define the room identity (desks in classrooms, beds in clinic, tables in cafe, stainless equipment in culinary labs); stripping them turns functional rooms into empty generic boxes.
      - **Enforce strict wall cut-height (1.2m – 1.4m sill height):** High walls cast shadows that obscure desks and fixtures nestled along walls. Use high-angle dome lighting and ambient occlusion (SSAO) rather than low-angle directional sun shadows.
      - **Door swings stay at floor level:** Do not extrude 2D door swing arcs (`doors`, `A-DOOR`) into vertical 3D fences; treat door openings as clean floor-level threshold breaks.
      - **Zoned realistic flooring:** Assign physical materials by function (terrazzo in lobbies/hallways, timber/vinyl in classrooms, oak planks in cafe, hygienic mint vinyl in clinic, non-slip tile in restrooms, stainless/quarry tile in culinary kitchens).

11. **Runtime Game HUD & Pathfinding Integration (Dual-Mask Node 15 / Node 16 Sync):**
    - Deliverables under `02_3D_STYLE_FLOOR_PLANS/` and the 4+1 Floor Plan Studio (`output_1_clean_no_dims.png`, `output_2_flat_2d_color.png`, `output_3_3d_without_color.png`, `output_4_3d_color_coded.png`) feed directly into the Unity game HUD as presentation textures on `FloorPlanLibrary.FloorPlan` (`sheet2DClean`, `sheet2DColored`, `sheet3DClean`, `sheet3DColored`), with **Generation 4 (`output_4_3d_color_coded.png` — 3D Design With Flooring Colors, No Text)** bound as the default `previewSheet` (`PresentationStyle.ThreeDColored`). Always convert 8-bit palette (`mode=P`) PNGs to `RGB` before importing into Unity so `Texture2D.LoadImage` and uncompressed RGBA32 imports never fail or shift colors.
    - **Separate 3D Model vs. 2D/3D Sheet Masks (Node 16 vs. Node 15):** Because final 3D building meshes have shifted walls and different room proportions compared to original 2D architectural drawings, never project a single shared bounding box or unwarped 2D PDF mask onto both the 3D model and the 2D/3D floor plan. Use the 16-Node Pipeline Mapping (`plan_align.trace` + `plan_align.roomsync` + `<LVL>-coloured.json` + `<LVL>-colour-sheet.json`) to generate two coupled watershed masks per room ID (`id = 1..N`):
      - **Node 16 (`colour_model` -> Unity `plan.modelIdMap` / `<LVL>-rooms-id.png`):** Seed rooms from `reference_prior_box` in the upright 180°-rotated model frame and run `roomsync.sync_to_mesh(prior, walls, plate, mpp, ...)` locked strictly to the 3D model's SVG walls (`model[walls > 0] = 0; model[plate == 0] = 0`), then rotate 180° (`np.rot90(model, 2)`) back into native Unity 3D mesh coordinates for `MapSlabView`.
      - **Node 15 (`colour_sheet` -> Unity `plan.previewIdMap` / `<LVL>-preview-id.png` + `MapReferenceRegions`):** Run `roomsync.sync_to_mesh(source_prior, refwalls, plate, mpp, ...)` locked to the reference drawing walls, inverse-warp via `cv2.invertAffineTransform(M)` into the upright reference image frame, and extract multi-vertex contour polygons (`cv2.findContours` + `cv2.approxPolyDP`) and distance-transform peak `labelPixels` for `FloorPlanView`.
    - **Upright Sideways-Sheet Rotation (`reference_rotation_deg: 90` CW):** When source CAD sheets and generated variants are drawn sideways (e.g., `EDS-2F` through `EDS-9M` at `1491 × 1055` landscape, rotated 90° CCW relative to the upright building), rotate the reference variants **90° clockwise** (`Image.rotate(-90, expand=True)` -> `1055 × 1491` portrait) to match `<LVL>-coloured.json` (`"reference_rotation_deg": 90, "reference_rotation": "clockwise"`) so the 2D/3D floor plan card matches the upright 3D model side-by-side.
    - **Building-Specific Orientation & Connected Wing Seam Table (`/pipelines/pipeline-mapping`):**
      - **`EDS` (`EDS-GF`, `EDS-2F`..`EDS-9M`):** `model-plans/EDS/<level>-plan.png` is exported inverted (`180°` relative to upright `model-renders/EDS/<level>.png`). Rotate the 3D wall trace `180°` first; keep `EDS-GF` reference plans at `0°` and rotate `EDS-2F`..`EDS-9M` reference plans `90° CW` (`ROTATE_270`).
      - **`MAIN` (`MAIN-B`, `MAIN-GF`, `MAIN-2F`..`MAIN-7F`) & `MAIN_INFRA` (`MAIN_INFRA-1F`..`MAIN_INFRA-7F`):** In CKPT17 OBJ coordinates (`inches * 0.0254`, `X_world = -X_obj * 0.0254`), `MAIN` (`X = [14.38 m, 44.83 m]`) and `MAIN_INFRA` (`Main_Infrustructure_1st_floor` + `Main_Infrustructure_Building`, `X = [43.61 m, 77.92 m]`) connect physically along the shared structural seam **`X = 43.61 m .. 44.83 m` (`X_obj = -1716.74 in`)** across all 7 floor elevations (`Y = 33.20 m .. 67.36 m`). Rotate `MAIN-B` reference plans `90° CW` (`ROTATE_270`) and `MAIN-GF`..`MAIN-7F` reference plans `180°` (`ROTATE_180`) so the Theater Stage (`6F`/`7F`), Main Library (`5F`), and Canteen (`GF`, clipped at `0.78` height above the narrow South exterior ramp tail) align with the 3D model footprint. For `MAIN-7F` (`Main_8th_Floor_obj` roof shell), composite `6F-plan.png` (`Main_7th_Floor_obj`) with `7F-plan.png` so the upper Theater Mezzanine retains the 3D auditorium and stage walls.
    - **Recreating 3D Model Floor Plans with Interior Details from Modified 2D Plans (Piecewise Zone-by-Zone Transfer):**
      - Built 3D campus meshes differ in room proportions, internal partitions, and column spacing from 2D architectural sheets (e.g., `EDS-GF` has a horizontal partition splitting the upper-left kitchen bay, shifted Dish-Out/Elevator walls, and a right-shifted central stair core). A single global fit (`Node 05`) causes 3D walls and columns to slice across 2D kitchen islands, dining tables, bar stools, and labels.
      - To synthesize a clean 3D model floor plan enriched with 2D interior details (`<level>-merged.png` & `<level>-polished.png`):
        1. Use the upright **3D Model Floor Plan (`<level>-plan.svg` / `<level>-traced.png`)** as the authoritative structural skeleton (walls, square columns, elevator shaft, stair core).
        2. Strip thick outer perimeter walls (`cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))`) from the modified 2D floor plan so only interior fixtures, tables, counters, stools, doors, and labels remain.
        3. Warp each functional room zone independently (`src_box -> dst_box` into the corresponding 3D model room box) and clear a 3–6 px guard band around every 3D model wall and column (`detail_layer[cv2.dilate(walls_3d, np.ones((7, 7), np.uint8)) > 0] = 0`) so zero furniture or text strokes collide with 3D walls or columns.

## Procedure

### 1. Orientation & Coordinate Check
- Load the as-built architectural PDF and render upright at high resolution (≥200 DPI).
- Inspect the 3D model floor linework (`<L>-colour-model-ink.png` or `<L>-plan.png`).
- Determine rotation delta (typically 180° for CHTM/campus models where +Y is opposite to sheet north).
- Apply `np.rot90(model_img, 2)` to orient the model to match the drawing.

### 2. Room Identity & Partition Mapping
- Cross-reference model room IDs (`<L>-colour-model-id.png` and `<L>-rooms-color.json`) against the architectural room schedule.
- Explicitly override misidentified rooms (e.g., Computer Lab, Storage, Nurse Station vs Clinic Toilet) in a room mapping registry.
- Ensure non-enclosed areas (exterior ledges, balconies, entrance thresholds) are categorized appropriately rather than adopting adjacent interior colors.

### 3. Precision Wash Rendering
- For each room ID, fill mask pixels with the exact reference RGB.
- Detect room boundary edges (`(ids != shifted)`) and stroke with subtle border lines.
- Composite the model's wall linework mask on top in crisp dark ink (`(25, 25, 25)`).

### 4. Dual-Panel Sheet Assembly
- Format as standard A3 landscape (`3508 x 2480` at 210/300 DPI).
- Left panel: Upright architectural as-built drawing, cropped cleanly to plan boundaries with grid bubbles visible.
- Right panel: Upright 3D model plan with synchronized color wash.
- Bottom panel: Unified multi-column color legend showing swatches, room codes, room names, and measured areas.
- Export both vector PDF and high-res PNG to the target combined output directory (`COMBINE PATH FLOOR PLAN`).

### 5. Vector As-Built De-Cluttering & 2D Design Plan Generation
- Inspect the PDF's Optional Content Groups (OCGs / `/OC /ocN BDC ... EMC`).
- Filter out pure CAD annotation and permit clutter layers: `GRID`, `GRIDLINE`, `G-GRID`, `BORDER PAPER SIZE`, `DIMENSION`, `DIM`, and title blocks (`TBLK-MARGIN`, `TBLK-TEXT`, `TBLK-DIVIDERS`, `TBLK-MNR2`, `TBLK-MINOR LABEL`, `TBLK-MAJOR LABEL`, `A-TEXT`, `A-TTLB-MNR2`).
- **Never drop `.00` or `.1` OCG layers wholesale:** On `CHTM BLDG` (`1.pdf`–`12.pdf`) and `EDS BLDG` sheets, AutoCAD layers `.00` and `.1` carry perimeter retaining walls, stairwell enclosures, bay divider walls, and elevator pit walls alongside text. Strip text operators (`Tj`, `TJ`, `'`, `"`) from the content stream while preserving vector paths in `.00` and `.1`, and always verify wall completeness against the unstripped `original_source_plan.png`.
- In AutoCAD layer `0` (`/oc10`), strip outer sheet borders (`39684 x 27004`), logo XObjects (`/Xop1 Do`), and large dimension path blocks (>2000 bytes).
- Retain architectural layers: `Walls`, `A-WALL`, `A-WALL 3a`, `WALL-LOW PARTION`, `G-COLM`, `adjusted columns`, `PARKING`, `RAMP`, `VEHICLE`, `stairs`, `windows`, `RAILING`, `.00`, `.1`.
- Render at high resolution (`scale >= 2.0`–`3.0` with `pypdfium2`).
- For the **4+1 Floor Plan Generation Studio (`/pipelines/floorplans`)**, generate 4 active outputs per floor with **zero text, zero room labels/numbers, and zero measurements/grid bubbles**:
  1. `output_1_clean_no_dims.png`: Pure 2D architectural floor plan (complete walls, columns, doors, windows, stairs, fixtures on `#FFFFFF` white background, no text/measurements).
  2. `output_2_flat_2d_color.png`: Flat 2D functional color-coded floor plan (`#FFFFFF` white walls and rectangular columns with dark outlines, pastel room washes, no text/measurements).
  3. `output_3_3d_without_color.png`: True 90° top-down 3D extruded architectural maquette without flooring colors (extruded white walls with dark gray top caps, 3D wooden hinged doors, 3D white furniture/fixtures, neutral monochrome floor, no text/measurements).
  4. `output_4_3d_color_coded.png`: True 90° top-down 3D extruded architectural maquette with functional room flooring colors matching Output 2 (no text/measurements).
  5. `3d_realistic_interior` (5th Output): Keep on hold until owner video reference validation is complete.
- **Check `Reference/AsBuilt/REVISED` and Combined `SCIENCE BLDG` Wing Decomposition (`MAIN_INFRA`, `GYM`, `ARCHI`):**
  - Always check `D:\PROJECTS\03-Corllenium-UC-Game\Reference\AsBuilt\REVISED` (`BRS1.pdf`, `CHTM1.pdf`, `CHTM2.pdf`, `EDS2.pdf`–`EDS4.pdf`, `M1.pdf`, `M2.pdf`, `PE1.pdf`–`PE3.pdf`, `S1.pdf`–`S4.pdf`) for revised floor sheets before generating; when `BRS-4F` is updated (`U401–U405`, `Lobby`, `FT`, `Elev`, `Electl Rm`), regenerate all 4 outputs from the updated 4th floor plan.
  - `D:\PROJECTS\03-Corllenium-UC-Game\Reference\AsBuilt\SCIENCE BLDG` (`1.pdf`–`7.pdf`, plus revised `S1.pdf`–`S4.pdf`) combines three distinct campus wings on the same sheets: the left wing is **Main Infrastructure (`MAIN_INFRA-1F`..`MAIN_INFRA-7F`, abutting `MAIN` Building along the `X = 43.61 m` seam)**, the top-right wing is **Gymnasium (`GYM-1F`..`GYM-7F`: `GYMNASIUM`, `WEIGHTS ROOM`, `GYM CONTROL BOOTH`)**, and the bottom-right wing is **Architecture (`ARCHI-1F`..`ARCHI-7F`: `ARCH'L WORK-STATION S416`, `THESIS RM S412`, `ARCHITECTURE OFFICE S501`)**. Split each sheet by wing so `MAIN_INFRA`, `GYM`, and `ARCHI` each have dedicated 7-floor unit directories (`output_1`..`output_4`) and 16-node pipeline mappings.
  - When Phone Codex reaches usage limits, run single-worker desktop `codex-sol` (`gpt-6.1-sol`, `--no-failover`) with `--enable image_generation --enable view_image` and isolated `CODEX_HOME` (`D:\SOFTWARE\CODEX DATA\corllenium-team\codex-fast-home`) to invoke native `image_gen__imagegen` without MCP startup hangs.
- **Synchronize Floating Floor Studio Modal & Building Filter State (`/pipelines/floorplans`):**
  - Derive a synchronous `activeUnit` from `selectedCode` (`FLOORPLAN_UNIT_PRESETS`) whenever `unit === null || unit.code !== selectedCode`, update `selectedCode` to the first floor of the selected building when clicking a Building Filter button, and pass `key={activeUnit.code}` to `FourOutputsBoard`, `ReferenceMapValidator`, and `FloorModelTexturePreview`.
  - Strip stale `EDS-GF` fallback room codes (`BARRACKS`, `CANTEEN`, `CATERING_OFFICE`, `SALAD_BAR`, `UC_BROADCASTING_CENTER`, etc.) from non-`EDS-GF` units and bind `ReferenceMapValidator` / `FloorModelTexturePreview` backdrops to `/floorplans/${unitCode}/output_1_clean_no_dims.png` and `/floorplans/${unitCode}/output_4_3d_color_coded.png` (defaulting `FloorModelTexturePreview` to `3d_color_coded` while `3d_realistic_interior` is held) so non-`EDS` floors never display `EDS-GF` rooms, prompts, or map backdrops.

## Pitfalls

- *Dropping `.00` and `.1` OCG layers when stripping dimensions:* On campus CAD sheets (especially `CHTM BLDG` and `EDS BLDG`), perimeter retaining walls, stairwell walls, bay dividers, and elevator pit walls reside on `.00` and `.1`. Dropping those layers erases outer building walls; keep their vector paths and remove only text-showing operators (`Tj`, `TJ`, `'`, `"`), then verify against the unstripped source sheet so no perimeter or interior wall is missing.
- *Merging raised stage platforms into auditorium floor or open-to-below voids:* On theater and upper-gallery sheets (`MAIN-6F`, `MAIN-7F`), never color the trapezoidal `STAGE` platform (between the front stage stairs, angled proscenium walls, and rear stage wall) with the auditorium seating green (`#C6E9B9`) or leave it uncolored white (`#FFFFFF`) with the `OPEN TO BELOW` void. Always give the stage platform its own distinct warm amber/oak flooring wash (`#FBD5A5`) on both the main theater floor and the upper gallery level.
- *Confusing flat 2D de-cluttered CAD drawings with 3D clean floor plans:* When the user requests a 3D clean floor plan (top-down in 2D format), never present flat 2D black-and-white vector line art. A 3D-style floor plan requires extruded volumetric wall height, beveled caps, realistic surface textures (concrete, timber, tile, porcelain, linen), and ambient occlusion/cast shadows. Store 2D flat line art strictly under `01_2D_COLOR_CODED_PLANS/DE_CLUTTERED_2D_NO_CARS/`, never under `02_3D_STYLE_FLOOR_PLANS/`.
- *Substituting SketchUp cutaway 3D meshes for 2D design floor plans:* When the user requests a design floor plan, never provide a top-down chunky 3D polygon screenshot from SketchUp; deliver a crisp 2D presentation floor plan generated from the vector as-built linework.
- *In-memory PDF stream replacement failure in pypdf:* In `pypdf`, `page.get_contents()` returns a merged virtual `ContentStream`. Modifying it does not update the underlying stream dictionary when `page['/Contents']` is an `ArrayObject`. Either modify each stream object via `ref.get_object().set_data(...)` or reassign `page[pypdf.generic.NameObject('/Contents')]` before writing.
- *Retaining AutoCAD layer 0 without filtering:* Technical dimensions and outer paper borders often reside in AutoCAD layer `0` alongside valid room and parking slot numbers. Blindly keeping layer `0` reintroduces dimension strings and page borders; filter out large dimension path blocks (>2000 bytes) and page-boundary vectors while keeping text markers.
- *Inverting the drawing to match model coords:* Flipping the drawing upside down makes text illegible to human reviewers; always transform the model into the drawing's frame.
- *Oversized sanitary fills:* Small toilets adjacent to clinics or offices will flood the main room if watershed seeds lack bounding barriers; verify area ratios before accepting room classifications.
- *Spatial misplacement of specialized labs:* Computer labs or seminar spaces adjacent to main lobbies can be erroneously attributed to secondary appendages if segmentation seeds lack spatial constraints; pin explicitly in `room_mapping.py`.
- *Unmatched palette swatches:* Never guess RGB values; sample directly from verified reference PDFs or use established palette constants.
- *Negative bounding slice corruption:* When computing padded crops (`y0 = ys.min() - pad`), if `ys.min() < pad`, `y0` becomes negative; NumPy slice `arr[-13:1673]` yields an empty array `(0, W, C)` which silently turns into solid black/corrupted images upon resize. Always clamp with `max(0, ...)` and `min(dim, ...)`.
- *Solid dark walls in presentation sheets:* Solid black walls overwhelm delicate pale room wash colors; keep walls and columns white with dark perimeter ink so columns and door openings remain legible.
- *Folding door & threshold line corridor cutoff:* Accordion doors or threshold markers on drawings cause segmentation algorithms to halt, leaving open corridors as unassigned ID 0 white space. Explicitly bridge circulation corridors to exterior wall/bridge thresholds.
- *Bleeding fills into hollow wall cavities:* Wireframe ink models only define boundary strokes, leaving wall interiors as empty space. Do not broadly flood unassigned space without wall contour polygon clipping, or restrict coordinates strictly to the open passage between inner wall faces.
- *Unconstrained utility room leakage:* Small storage rooms and pipe chases leak through door gaps during watershed expansion; constrain their bounding box strictly to their four walls and reassign any leaked overflow back to the surrounding parent room wash.
- *Crooked or stepped open-zone boundaries:* Morphological algorithms produce jagged diagonal notches across open areas lacking walls (e.g., lobby meeting cafe); replace with a straight vertical or horizontal line aligning with structural column centers.
- *Inventing artificial color patches for unmodeled cubicles:* When the 3D model lacks physical walls for a minor fixture or cubicle (e.g. clinic toilet), never paint a floating geometric color block in open floor space; keep the room uniformly washed in its primary functional color.
- *Exterior ledge color crossing window lines:* Balcony and ledge colors must stop at the exterior wall and window envelope; clip exterior fills so they never bleed into interior floor space.
- *Scattered output files across unorganized folders:* Always organize deliverables under `04-DOCS/FLOOR PLAN FIXING/` into clear numbered subdirectories (`01-COLOR-CODED-3D-MODELS`, `02-ASBUILT-DRAWINGS`, `COMBINE PATH FLOOR PLAN`) accompanied by a directory `README.md`.
- *Reusing 2D sheet masks directly on inaccurate 3D floor meshes (or vice versa):* Final 3D building meshes frequently have shifted walls or merged partitions relative to the 2D as-built drawing; projecting one mask onto both views causes room highlights to cross walls or land in adjacent rooms. Always bind Node 16 (`colour_model` watershed locked to `<LVL>-plan.svg` 3D walls) to `plan.modelIdMap` and Node 15 (`colour_sheet` watershed locked to reference drawing walls) to `plan.previewIdMap` and `MapReferenceRegions`.
- *Importing sideways landscape floorplan variants without 90° CW normalization:* Upper-floor sheets drawn sideways on landscape CAD pages (such as `EDS 2F`–`9M`) appear rotated 90° CCW relative to the upright 3D floor slab unless rotated 90° CW (`rotate(-90, expand=True)`) per `<LVL>-coloured.json`'s `reference_rotation_deg: 90`.
- *Compositing `source_no_text_no_dims.png` over `output_1_clean_no_dims.png` with different crop boxes:* When `source_no_text_no_dims.png` retains outer corridor labels (`HALL WAY`) or margin strokes, its bounding box differs from `output_1_clean_no_dims.png`, creating a double-exposure ghost offset on `<level>-aligned.png` and `<level>-flooring.png`. Always warp from a single clean reference source (`output_1_clean_no_dims.png` / `output_2_flat_2d_color.png`) using one unified crop box.
- *Leaving white furniture islands unclosed before `roomsync.sync_to_mesh`:* Color-coded reference sheets (`output_2_flat_2d_color.png`) draw white desks and tables inside colored rooms; leaving those interior islands as `ID 0` with a small `reach_m` produces white holes inside classrooms and auditoriums on `<level>-coloured.png`. Close interior furniture islands inside the closed 3D floor plate silhouette and pass `reach_m >= 12.0` so room colors fill wall-to-wall up to `mesh_walls_bold`.
- *Omitting `ord` and `key` on `catalog.json` pipeline run nodes:* `computeGraphLayout()` in `lib/planAlign/math.ts` indexes the 16-node DAG by `node.ord` (`0..15`) and `node.key` (`cut`, `plan_columns`, ..., `colour_model`). Supplying only `id` and `index` (`1..16`) causes the 16-node SVG graph to render blank; always include both `ord`/`key` and `index`/`id` on every node entry.
- *Running pytest when absent:* Do not call `pytest` on Windows environments where it is uninstalled; invoke `py -3.12 -m unittest tests/test_*.py` directly.
