"""Generate 1 Master Intake Router + 8 Building-Specialized n8n workflows for UC Engine V3.

Each building workflow contains a Floor Switch routing to the exact ALL8 Blender floor mesh
(except MAIN_INFRA_WHOLE which runs as a single whole-building model) and dispatches into
the shared Engine V3 ICM API (http://corllenium-engine-v3-pc:8055/api/v3/*).
"""

from __future__ import annotations

import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent / "buildings"
OUT_DIR.mkdir(parents=True, exist_ok=True)

BUILDINGS = [
    {
        "id": "ucV3BldgCHTM0001",
        "code": "CHTM",
        "name": "UC Engine V3 — 01 CHTM Building (12 Floors)",
        "webhook": "engine-v3-chtm",
        "axis_angle": 0,
        "whole_model": False,
        "floors": [
            ("CHTM_F01", "CHTM_1st_floor_obj"),
            ("CHTM_F02", "Chtm_2nd_floor"),
            ("CHTM_F03", "CHTM_3rd_floor"),
            ("CHTM_F04", "CHTM_4th_floor"),
            ("CHTM_F05", "CHTM_5ft_floor_obj"),
            ("CHTM_F06", "CHTM_6ft_floor_obj"),
            ("CHTM_F07", "CHTM_7th_floor_obj"),
            ("CHTM_F08", "CHTM_8th_floor_obj"),
            ("CHTM_F09", "CHTM_9th_floor_obj"),
            ("CHTM_F10", "CHTM_10th_floor_obj"),
            ("CHTM_F11", "CHTM_11th_floor_obj"),
            ("CHTM_F12", "CHTM_12th_floor_obj"),
        ],
    },
    {
        "id": "ucV3BldgBRS00002",
        "code": "BRS",
        "name": "UC Engine V3 — 02 BRS Building (12 Floors)",
        "webhook": "engine-v3-brs",
        "axis_angle": 0,
        "whole_model": False,
        "floors": [
            ("BRS_1F", "BRS_1st_floor_obj"),
            ("BRS_2F", "BRS_2nd_floor_obj"),
            ("BRS_3F", "BRS_3rd_floor_obj"),
            ("BRS_4F", "BRS_4th_floor_obj"),
            ("BRS_5F", "BRS_5th_floor_obj"),
            ("BRS_6F", "BRS_6th_floor_obj"),
            ("BRS_7F", "BRS_7th_floor_obj"),
            ("BRS_8F", "BRS_8th_floor_obj"),
            ("BRS_9F", "BRS_9th_floor_obj"),
            ("BRS_10F", "BRS_10th_floor_obj"),
            ("BRS_11F", "BRS_11th_floor_obj"),
            ("BRS_12F", "BRS_12th_floor_obj"),
        ],
    },
    {
        "id": "ucV3BldgEDS00003",
        "code": "EDS",
        "name": "UC Engine V3 — 03 EDS Building (11 Floors)",
        "webhook": "engine-v3-eds",
        "axis_angle": 0,
        "whole_model": False,
        "floors": [
            ("EDS_1F", "EDS_1st_Floor"),
            ("EDS_2F", "Eds_2nd_Floor_obj"),
            ("EDS_3F", "EDS_3rd_Floor"),
            ("EDS_4F", "EDS_4th_Floor"),
            ("EDS_5F", "Eds_5ft_Floor_obj"),
            ("EDS_6F", "Eds_6th_Floor_obj"),
            ("EDS_7F", "Eds_7th_Floor_obj"),
            ("EDS_8F", "Eds_8th_Floor_obj"),
            ("EDS_9F", "Eds_9th_Floor_obj"),
            ("EDS_10F", "Eds_10th_Floor_obj"),
            ("EDS_11F", "Eds_11th_Floor_obj"),
        ],
    },
    {
        "id": "ucV3BldgARCH0004",
        "code": "ARCH",
        "name": "UC Engine V3 — 04 ARCH Building (7 Floors + Stairs)",
        "webhook": "engine-v3-arch",
        "axis_angle": 0,
        "whole_model": False,
        "floors": [
            ("ARCH_1F", "Arch_1F"),
            ("ARCH_2F", "Arch_2F"),
            ("ARCH_3F", "Arch_3F"),
            ("ARCH_4F", "Arch_4F"),
            ("ARCH_5F", "Arch_5F"),
            ("ARCH_6F", "Arch_6F"),
            ("ARCH_7F", "Arch_7F"),
            ("ARCH_STAIRS", "Architecture_emergency_stairs"),
        ],
    },
    {
        "id": "ucV3BldgGYM00005",
        "code": "GYM",
        "name": "UC Engine V3 — 05 GYM Building (5 Floors · 18deg Axis)",
        "webhook": "engine-v3-gym",
        "axis_angle": 18,
        "whole_model": False,
        "floors": [
            ("GYM_1F", "Gymnasium_1st_Floor"),
            ("GYM_2F", "Gymnasium_2nd_floor_obj"),
            ("GYM_3F", "Gymnasium_3rd_floor_obj"),
            ("GYM_4F", "Gymnasium_4th_floor_obj"),
            ("GYM_5F", "Gymnasium_5th_floor_and_roof"),
        ],
    },
    {
        "id": "ucV3BldgPE000006",
        "code": "PE",
        "name": "UC Engine V3 — 06 PE Building (6 Floors)",
        "webhook": "engine-v3-pe",
        "axis_angle": 0,
        "whole_model": False,
        "floors": [
            ("PE_1F", "PE_1st_Floor"),
            ("PE_2F", "PE_2nd_Floor"),
            ("PE_3F", "PE_3rd_Floor_obj"),
            ("PE_4F", "PE_4th_Floor_obj"),
            ("PE_5F", "PE_5ft_Floor_obj"),
            ("PE_6F", "PE_6th_Floor_obj"),
        ],
    },
    {
        "id": "ucV3BldgMAIN0007",
        "code": "MAIN",
        "name": "UC Engine V3 — 07 MAIN Building (6 Floors + Shell)",
        "webhook": "engine-v3-main",
        "axis_angle": 0,
        "whole_model": False,
        "floors": [
            ("MAIN_1F", "Main_1st_Floor_obj"),
            ("MAIN_2F", "Main_2nd_Floor_obj"),
            ("MAIN_3F", "Main_3RD_Floor_obj1"),
            ("MAIN_6F", "Main_6ft_Floor_obj"),
            ("MAIN_7F", "Main_7th_Floor_obj"),
            ("MAIN_8F", "Main_8th_Floor_obj"),
            ("MAIN_SHELL", "MAIN_BUILDING"),
        ],
    },
    {
        "id": "ucV3BldgINFRA008",
        "code": "MAIN_INFRA",
        "name": "UC Engine V3 — 08 MAIN_INFRA (Whole Building Model)",
        "webhook": "engine-v3-main-infra",
        "axis_angle": 0,
        "whole_model": True,
        "floors": [
            ("MAIN_INFRA_WHOLE", "MAIN_INFRA_WHOLE_Building"),
        ],
    },
]


def build_building_workflow(b: dict) -> dict:
    floor_map_json = json.dumps(dict(b["floors"]))
    default_floor, default_obj = b["floors"][0]

    resolve_js = (
        f"const FLOOR_MAP = {floor_map_json};\n"
        f"const body = $input.first().json.body || $input.first().json;\n"
        f"const rawCode = String(body.floorCode || body.floorId || '{default_floor}').toUpperCase().trim();\n"
        f"const altF = rawCode.replace(/_F0?(\\d+)$/, '_$1F');\n"
        f"const altZero = rawCode.replace(/_(\\d)F$/, '_F0$1').replace(/_(\\d\\d)F$/, '_F$1');\n"
        f"const floorCode = FLOOR_MAP[rawCode] ? rawCode : (FLOOR_MAP[altF] ? altF : (FLOOR_MAP[altZero] ? altZero : rawCode));\n"
        f"const blenderObject = FLOOR_MAP[floorCode] || body.floorUnderFeetObject || body.hitObjectName || body.blenderObject || '{default_obj}';\n"
        f"return [{{ json: {{\n"
        f"  buildingCode: '{b['code']}',\n"
        f"  wholeModel: {str(b['whole_model']).lower()},\n"
        f"  axisAngleDeg: {b['axis_angle']},\n"
        f"  floorCode,\n"
        f"  rawFloorCode: rawCode,\n"
        f"  blenderObject,\n"
        f"  comment: body.comment || '',\n"
        f"  targetArea: body.targetArea || '',\n"
        f"  worldPosition: body.worldPosition || null,\n"
        f"  playerPosition: body.playerPosition || null,\n"
        f"  cameraPose: body.cameraPosition ? {{ position: body.cameraPosition, forward: body.cameraForward, right: body.cameraRight, up: body.cameraUp, fov_deg: body.cameraFov }} : null,\n"
        f"  annotationBounds: body.annotationBounds || null,\n"
        f"  hitObjectName: body.hitObjectName || blenderObject,\n"
        f"  hitMaterialName: body.hitMaterialName || '',\n"
        f"  screenshotFilename: body.screenshotFilename || body.screenshotName || 'capture.png',\n"
        f"  screenshotBase64: body.screenshotBase64 || '',\n"
        f"  relayedBy: body.relayedBy || '',\n"
        f"  relayedAtUtc: body.relayedAtUtc || '',\n"
        f"  defectClass: body.defectClass || 'V3-02',\n"
        f"  icmWorkspace: '/data/workspace/icm'\n"
        f"}} }}];"
    )

    nodes = [
        {
            "parameters": {
                "httpMethod": "POST",
                "path": b["webhook"],
                "responseMode": "onReceived",
                "options": {},
            },
            "id": f"{b['code'].lower()}-wh",
            "name": f"{b['code']} Intake Webhook",
            "type": "n8n-nodes-base.webhook",
            "typeVersion": 2,
            "position": [160, 300],
            "webhookId": b["webhook"],
        },
        {
            "parameters": {"jsCode": resolve_js},
            "id": f"{b['code'].lower()}-resolve",
            "name": f"Resolve {b['code']} Floor & Target XYZ",
            "type": "n8n-nodes-base.code",
            "typeVersion": 2,
            "position": [420, 300],
        },
        {
            "parameters": {
                "method": "POST",
                "url": "http://corllenium-engine-v3-pc:8055/api/v3/intake/classify",
                "sendBody": True,
                "specifyBody": "json",
                "jsonBody": "={{ JSON.stringify({ comment: $json.comment, floor_name: $json.blenderObject, source: 'unity' }) }}",
                "options": {"timeout": 15000},
            },
            "id": f"{b['code'].lower()}-triage",
            "name": "ICM 01 · Second Brain Triage",
            "type": "n8n-nodes-base.httpRequest",
            "typeVersion": 4.2,
            "position": [680, 300],
        },
        {
            "parameters": {
                "method": "POST",
                "url": "http://corllenium-engine-v3-pc:8055/api/v3/pilot/run",
                "sendBody": True,
                "specifyBody": "json",
                "jsonBody": "={{ (function(){ const r = $('Resolve " + b['code'] + " Floor & Target XYZ').first().json; return JSON.stringify({ object_name: r.blenderObject, floor_code: r.floorCode, axis_angle: " + str(b['axis_angle']) + ", comment: r.comment, screenshot_filename: r.screenshotFilename, screenshot_base64: r.screenshotBase64, world_position: r.worldPosition, player_position: r.playerPosition, camera_pose: r.cameraPose, annotation_bounds: r.annotationBounds, hit_object_name: r.hitObjectName, hit_material_name: r.hitMaterialName, relayed_by: r.relayedBy, relayed_at_utc: r.relayedAtUtc, defect_class: $json.defect_class || 'V3-02' }); })() }}",
                "options": {"timeout": 120000},
            },
            "id": f"{b['code'].lower()}-icm-run",
            "name": "ICM 02-05 · Isolated Floor Repair & Visual QA",
            "type": "n8n-nodes-base.httpRequest",
            "typeVersion": 4.2,
            "position": [960, 300],
        },
        {
            "parameters": {
                "resume": "webhook",
                "options": {},
            },
            "id": f"{b['code'].lower()}-approve",
            "name": "Stage 6 · Owner Visual Approval Gate",
            "type": "n8n-nodes-base.wait",
            "typeVersion": 1.1,
            "position": [1240, 300],
        },
    ]

    connections = {
        f"{b['code']} Intake Webhook": {
            "main": [[{"node": f"Resolve {b['code']} Floor & Target XYZ", "type": "main", "index": 0}]]
        },
        f"Resolve {b['code']} Floor & Target XYZ": {
            "main": [[{"node": "ICM 01 · Second Brain Triage", "type": "main", "index": 0}]]
        },
        "ICM 01 · Second Brain Triage": {
            "main": [[{"node": "ICM 02-05 · Isolated Floor Repair & Visual QA", "type": "main", "index": 0}]]
        },
        "ICM 02-05 · Isolated Floor Repair & Visual QA": {
            "main": [[{"node": "Stage 6 · Owner Visual Approval Gate", "type": "main", "index": 0}]]
        },
    }

    return {
        "id": b["id"],
        "name": b["name"],
        "active": False,
        "nodes": nodes,
        "connections": connections,
        "settings": {"executionOrder": "v1"},
        "versionId": f"v3-{b['code'].lower()}-1",
    }


def build_specialist_3d_workflow() -> dict:
    prep_js = """
const body = $input.first().json.body || $input.first().json;
const comment = String(body.comment || '').trim();
const floorCode = String(body.floorCode || body.floorId || 'MAIN_SHELL').toUpperCase();
return [{
  json: {
    ...body,
    floorCode,
    lane: 'specialist_3d_modeling',
    requiresSpecialistBlender: true,
    queueStatus: 'queued_specialist_3d_modeling',
    queuedUtc: new Date().toISOString(),
  }
}];
""".strip()

    return {
        "id": "ucV3Specialist3D01",
        "name": "UC Engine V3 — 09 Specialist 3D Modeling & Removal Workflow",
        "active": False,
        "nodes": [
            {
                "parameters": {
                    "httpMethod": "POST",
                    "path": "engine-v3-specialist-3d",
                    "responseMode": "onReceived",
                    "options": {},
                },
                "id": "spec3d-wh",
                "name": "Specialist 3D Modeling Intake Webhook",
                "type": "n8n-nodes-base.webhook",
                "typeVersion": 2,
                "position": [180, 300],
                "webhookId": "engine-v3-specialist-3d",
            },
            {
                "parameters": {"jsCode": prep_js},
                "id": "spec3d-prep",
                "name": "Tag Specialist 3D Queue & Preserve Evidence",
                "type": "n8n-nodes-base.code",
                "typeVersion": 2,
                "position": [440, 300],
            },
            {
                "parameters": {
                    "method": "POST",
                    "url": "http://corllenium-engine-v3-pc:8055/api/v3/jobs/run",
                    "sendBody": True,
                    "specifyBody": "json",
                    "jsonBody": "={{ JSON.stringify({ floor_code: $json.floorCode, building_code: $json.buildingCode || '', comment: $json.comment || '', target_area: $json.targetArea || '', hit_object_name: $json.hitObjectName || '', hit_material_name: $json.hitMaterialName || '', floor_under_feet_object: $json.floorUnderFeetObject || '', world_position: $json.worldPosition || null, player_position: $json.playerPosition || null, camera_pose: $json.cameraPose || null, annotation_bounds: $json.annotationBounds || null, screenshot_base64: $json.screenshotBase64 || $json.screenshotDataUrl || '', screenshot_name: $json.screenshotName || 'f9_specialist.png', lane: 'specialist_3d_modeling', batch_key: $json.batchKey || '' }) }}",
                    "options": {"timeout": 30000},
                },
                "id": "spec3d-dispatch",
                "name": "Log Specialist 3D Job on Engine V3 PC",
                "type": "n8n-nodes-base.httpRequest",
                "typeVersion": 4.2,
                "position": [720, 300],
            },
            {
                "parameters": {"resume": "webhook", "options": {}},
                "id": "spec3d-approve",
                "name": "Specialist 3D Visual Verification Gate",
                "type": "n8n-nodes-base.wait",
                "typeVersion": 1.1,
                "position": [980, 300],
            },
        ],
        "connections": {
            "Specialist 3D Modeling Intake Webhook": {
                "main": [[{"node": "Tag Specialist 3D Queue & Preserve Evidence", "type": "main", "index": 0}]]
            },
            "Tag Specialist 3D Queue & Preserve Evidence": {
                "main": [[{"node": "Log Specialist 3D Job on Engine V3 PC", "type": "main", "index": 0}]]
            },
            "Log Specialist 3D Job on Engine V3 PC": {
                "main": [[{"node": "Specialist 3D Visual Verification Gate", "type": "main", "index": 0}]]
            },
        },
        "settings": {"executionOrder": "v1"},
        "versionId": "v3-specialist-3d-1",
    }


def build_master_router() -> dict:
    batcher_js = """
const body = $input.first().json.body || $input.first().json;
const raw = String(body.buildingCode || body.floorCode || body.floorId || body.hitObjectName || 'CHTM_F01').toUpperCase();
let targetWebhook = 'engine-v3-chtm';
let buildingCode = 'CHTM';
if (raw.includes('MAIN_INFRA') || raw.includes('INFRA')) { buildingCode = 'MAIN_INFRA'; targetWebhook = 'engine-v3-main-infra'; }
else if (raw.startsWith('BRS')) { buildingCode = 'BRS'; targetWebhook = 'engine-v3-brs'; }
else if (raw.startsWith('EDS')) { buildingCode = 'EDS'; targetWebhook = 'engine-v3-eds'; }
else if (raw.startsWith('ARCH')) { buildingCode = 'ARCH'; targetWebhook = 'engine-v3-arch'; }
else if (raw.startsWith('GYM')) { buildingCode = 'GYM'; targetWebhook = 'engine-v3-gym'; }
else if (raw.startsWith('PE_') || raw.startsWith('PE ')) { buildingCode = 'PE'; targetWebhook = 'engine-v3-pe'; }
else if (raw.startsWith('MAIN')) { buildingCode = 'MAIN'; targetWebhook = 'engine-v3-main'; }

const floorKey = String(body.floorCode || body.floorId || buildingCode).toUpperCase();
const nowIso = new Date().toISOString();
const batchKey = `${buildingCode}:${floorKey}:${nowIso.slice(0, 13)}`;
return [{
  json: {
    ...body,
    buildingCode,
    batchKey,
    receivedUtc: nowIso,
    autoFixWebhookUrl: `http://127.0.0.1:5678/webhook/${targetWebhook}`,
    specialistWebhookUrl: 'http://127.0.0.1:5678/webhook/engine-v3-specialist-3d',
  }
}];
""".strip()

    lane_router_js = """
const item = $input.first().json;
const cmt = String(item.comment || '').toLowerCase();
const needsSpecialist = /(remove|removed|remvoed|model properly|modleing|shapping|shaping|slant|build and cover|need to be model|impacting|minecraft block|not part of the build)/.test(cmt);
const lane = needsSpecialist ? 'specialist_3d_modeling' : 'auto_fix_building';
const targetWebhookUrl = needsSpecialist ? item.specialistWebhookUrl : item.autoFixWebhookUrl;
return [{
  json: {
    ...item,
    lane,
    needsSpecialist,
    targetWebhookUrl,
  }
}];
""".strip()

    return {
        "id": "ucV3MasterRouter01",
        "name": "UC Engine V3 — 00 Master Intake Router (Dual-Lane + Batcher)",
        "active": False,
        "nodes": [
            {
                "parameters": {
                    "httpMethod": "POST",
                    "path": "engine-v3-intake",
                    "responseMode": "onReceived",
                    "options": {},
                },
                "id": "router-wh",
                "name": "Unity F9 & Dashboard Intake Webhook",
                "type": "n8n-nodes-base.webhook",
                "typeVersion": 2,
                "position": [160, 300],
                "webhookId": "engine-v3-intake",
            },
            {
                "parameters": {"jsCode": batcher_js},
                "id": "router-batcher",
                "name": "Multi-Request Queue & Floor Batcher",
                "type": "n8n-nodes-base.code",
                "typeVersion": 2,
                "position": [410, 300],
            },
            {
                "parameters": {"jsCode": lane_router_js},
                "id": "router-lane",
                "name": "Complexity & Dual-Lane Router (Auto-Fix vs Specialist 3D)",
                "type": "n8n-nodes-base.code",
                "typeVersion": 2,
                "position": [680, 300],
            },
            {
                "parameters": {
                    "method": "POST",
                    "url": "={{ $json.targetWebhookUrl }}",
                    "sendBody": True,
                    "specifyBody": "json",
                    "jsonBody": "={{ JSON.stringify($json) }}",
                    "options": {"timeout": 15000},
                },
                "id": "router-dispatch",
                "name": "Dispatch to Active Workflow Lane",
                "type": "n8n-nodes-base.httpRequest",
                "typeVersion": 4.2,
                "position": [960, 300],
            },
        ],
        "connections": {
            "Unity F9 & Dashboard Intake Webhook": {
                "main": [[{"node": "Multi-Request Queue & Floor Batcher", "type": "main", "index": 0}]]
            },
            "Multi-Request Queue & Floor Batcher": {
                "main": [[{"node": "Complexity & Dual-Lane Router (Auto-Fix vs Specialist 3D)", "type": "main", "index": 0}]]
            },
            "Complexity & Dual-Lane Router (Auto-Fix vs Specialist 3D)": {
                "main": [[{"node": "Dispatch to Active Workflow Lane", "type": "main", "index": 0}]]
            },
        },
        "settings": {"executionOrder": "v1"},
        "versionId": "v3-master-router-2",
    }


def main() -> None:
    router = build_master_router()
    (OUT_DIR / "00_master_intake_router.json").write_text(json.dumps(router, indent=2), encoding="utf-8")
    for idx, b in enumerate(BUILDINGS, start=1):
        wf = build_building_workflow(b)
        fname = f"{idx:02d}_{b['code'].lower()}_building_workflow.json"
        (OUT_DIR / fname).write_text(json.dumps(wf, indent=2), encoding="utf-8")
    spec = build_specialist_3d_workflow()
    (OUT_DIR / "09_specialist_3d_modeling_workflow.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    print(f"GENERATED_10_WORKFLOWS_IN {OUT_DIR}")


if __name__ == "__main__":
    main()
