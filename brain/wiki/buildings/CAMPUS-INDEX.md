# UC Campus Buildings Index (`ALL8 v2.0.11` — 67 Floor Objects)

> Source baseline: `D:/PROJECTS/06-Environment-Authoring/BLENDER/UC-Campus-Repaired-Combined-ALL8-FullCampus-v2.0.11-20261212.blend` (`288,322` polys, `779,077` tris, `15` materials, `34/34` packed images).

| Building Group | Key Floor Objects | Top Measured V3 Priorities | Status |
| :--- | :--- | :--- | :--- |
| **Gymnasium (`GYM`)** | `Gymnasium_1st_Floor` .. `Gymnasium_5th_floor_and_roof` | `V3-01` plinth slits (`46,497` open vertical plinth edges), `V3-02` N-gons, `V3-04` FL1 `z=35.185` ceramic ceiling | Pilot verified on `Gymnasium_1st_Floor` (`0.9817` SSIM) |
| **Main Building (`MAIN`)** | `MAIN_BUILDING`, `Main_2nd_Floor_obj` .. `Main_7th_Floor_obj` | `V3-01` plinth slits (`16,765+`), `V3-03` floor UV direction, unused mat slots | Queued (Phase E) |
| **Main Infrastructure (`MAIN_INFRA`)** | `MAIN_INFRA_WHOLE_Building` | `non_manifold: 1,777`, `ngons: 3,158`, `plinth_v_open: 2,622` | Active `v1.4.10` handoff in `d9594320` |
| **Architecture (`ARCHI`)** | `Arch_7F`, `Architecture_emergency_stairs`, lower floors | `non_manifold: 330` (`Arch_7F`), `ngons: 3,109` (stairs) | Queued (Phase E) |
| **BRS** | `BRS_1st..5th_floor_obj` | `V3-08` small vertical wall-edge openings per floor, `V3-01` plinth slits | Queued (Phase E) |
| **EDS** | `Eds_1st..9th_Floor_obj` | `ngons: 1,111`, `plinth_v_open: 1,336` (`Eds_9th_Floor_obj`) | Queued (Phase E) |
| **CHTM / PE / Bridge** | `CHTM_*`, `PE_*`, `SKP_Bridge_Only` | `SKP_Bridge_Only` `plinth_v_open: 4,134` | Queued (Phase E) |
