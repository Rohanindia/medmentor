"""
MedMentor MCP Server
====================
Exposes FHIR-based clinical tools for the MedMentor AI tutor agent.
Uses the public HAPI FHIR R4 sandbox (no auth needed for testing).

Tools exposed:
  - get_patient_case     : Fetch a patient with conditions & medications
  - get_lab_results      : Fetch lab observations for a patient
  - get_drug_interactions: Report that interaction checking is unavailable
  - get_clinical_question: Generate a Socratic question from a patient case
"""

import asyncio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp import types

from clinical import DEFAULT_LAB_RESULTS, MAX_LAB_RESULTS, run_tool

app = Server("medmentor-mcp")

# ── Helper ────────────────────────────────────────────────────────────────────
# ── Tool 1: get_patient_case ──────────────────────────────────────────────────
@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="get_patient_case",
            description=(
                "Fetch a FHIR sandbox record including demographics, "
                "active conditions, and current medications. Use this to create "
                "a clinical case study for a medical student."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "patient_id": {
                        "type": "string",
                        "description": "FHIR Patient resource ID (e.g. 'example' for sandbox)"
                    }
                },
                "required": ["patient_id"]
            }
        ),
        types.Tool(
            name="get_lab_results",
            description=(
                "Fetch recent laboratory observations (blood tests, vitals, etc.) "
                "for a given FHIR patient. Returns test name, value, unit, and date."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "patient_id": {
                        "type": "string",
                        "description": "FHIR Patient resource ID"
                    },
                    "max_results": {
                        "type": "integer",
                        "description": f"Maximum number of lab results to request (default {DEFAULT_LAB_RESULTS})",
                        "default": DEFAULT_LAB_RESULTS,
                        "minimum": 1,
                        "maximum": MAX_LAB_RESULTS,
                    }
                },
                "required": ["patient_id"]
            }
        ),
        types.Tool(
            name="get_drug_interactions",
            description="Drug interaction checks are unavailable. No assessment is performed.",
            inputSchema={"type": "object", "properties": {
                "drug_one": {"type": "string"}, "drug_two": {"type": "string"},
            }},
        ),
        types.Tool(
            name="get_clinical_question",
            description="Return a general practice question at the specified difficulty.",
            inputSchema={
                "type": "object",
                "properties": {
                    "patient_summary": {
                        "type": "string",
                        "description": "A text summary of the patient case"
                    },
                    "difficulty": {
                        "type": "string",
                        "enum": ["beginner", "intermediate", "advanced"],
                        "description": "Difficulty level of the question",
                        "default": "intermediate"
                    }
                },
                "required": ["patient_summary"]
            }
        ),
    ]


# ── Tool Handlers ─────────────────────────────────────────────────────────────
@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
    try:
        result = await run_tool(name, arguments)
    except Exception:
        return [types.TextContent(type="text", text="Clinical tool unavailable. No results returned.")]
    return [types.TextContent(type="text", text=result["result"])]


# ── Entry point ───────────────────────────────────────────────────────────────
async def main():
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())

if __name__ == "__main__":
    asyncio.run(main())
