"""Shared read-only HAPI test-server tools for the web and stdio MCP."""
import re

import httpx

FHIR_BASE = "https://hapi.fhir.org/baseR4"
DEFAULT_LAB_RESULTS = 10
MAX_LAB_RESULTS = 50
DRUG_UNAVAILABLE = "Drug interaction checking is unavailable. No interaction assessment was performed."


def interaction_request(message):
    # Keep explicit check requests out of the general tutor and translation paths.
    return bool(re.search(
        r"\binteract(?:ion|ions|s)?\b|\bcheck (?:my |these )?(?:drugs?|medicines?|medications?)\b|"
        r"\b(?:safe|take|mix|combine)\b.{0,100}\b(?:together|with|and)\b|"
        r"इंटरैक्शन|परस्पर क्रिया|दवा.{0,80}साथ|ಒಟ್ಟಿಗೆ|ಪರಸ್ಪರ ಕ್ರಿಯೆ",
        message, re.IGNORECASE))


def unavailable(message):
    return {"available": False, "result": message}


def _label(concept):
    if not isinstance(concept, dict):
        return "Not recorded"
    return concept.get("text") or next(
        (item["display"] for item in concept.get("coding", []) if item.get("display")),
        "Not recorded",
    )


async def _get(client, path, **params):
    response = await client.get(f"{FHIR_BASE}/{path}", params=params,
                                headers={"Accept": "application/fhir+json"})
    response.raise_for_status()
    return response.json()


async def _resources(client, kind, pid, **params):
    data = await _get(client, kind, patient=pid, **params)
    if data.get("resourceType") != "Bundle":
        raise ValueError("Expected a FHIR bundle")
    for entry in data.get("entry", []):
        record = entry["resource"]
        reference = record.get("subject", {}).get("reference", "")
        if (record.get("resourceType") == kind
                and reference in (f"Patient/{pid}", f"{FHIR_BASE}/Patient/{pid}")):
            yield record


async def _patient(client, pid):
    patient = await _get(client, f"Patient/{pid}")
    if patient.get("resourceType") != "Patient" or patient.get("id") != pid:
        return unavailable("Patient not found in the FHIR sandbox.")
    conditions = [_label(r.get("code")) async for r in
                  _resources(client, "Condition", pid, _count=5)]
    meds = [_label(r.get("medicationCodeableConcept")) async for r in
            _resources(client, "MedicationRequest", pid, _count=5)]
    name = (patient.get("name") or [{}])[0]
    full_name = " ".join([*name.get("given", []), name.get("family", "")]).strip()
    lines = ["**Patient Case (FHIR sandbox)**", f"Name: {full_name or 'Not recorded'}",
             f"Gender: {patient.get('gender', 'Not recorded')}",
             f"DOB: {patient.get('birthDate', 'Not recorded')}"]
    for title, items in (("Conditions", conditions), ("Medications", meds)):
        lines.append(f"**{title}**")
        lines.extend(f"  • {item}" for item in items or ["No records returned"])
    return {"available": True, "result": "\n".join(lines)}


async def _labs(client, pid, count):
    labs = []
    async for obs in _resources(client, "Observation", pid, category="laboratory",
                                _count=count, _sort="-date"):
        value = obs.get("valueQuantity", {})
        if value.get("value") is None:
            continue
        date = obs.get("effectiveDateTime", "")[:10]
        labs.append(f"  • {_label(obs.get('code'))}: {value['value']} {value.get('unit', '')} {date}")
    if not labs:
        return unavailable("No laboratory measurements returned for this patient.")
    # Enforce the requested limit even if the provider ignores _count.
    return {"available": True, "result": "**Lab Results (FHIR sandbox)**\n" + "\n".join(labs[:count])}


async def run_tool(name, arguments):
    if name == "get_drug_interactions":
        return unavailable(DRUG_UNAVAILABLE)
    if name == "get_clinical_question":
        questions = {
            "beginner": "What is the main finding in the case? What would you ask next?",
            "intermediate": "Which findings support your differential diagnosis, and what is missing?",
            "advanced": "What evidence would change your leading hypothesis? Explain your reasoning.",
        }
        level = arguments.get("difficulty")
        if not isinstance(level, str) or level not in questions:
            level = "intermediate"
        return {"available": True, "result": f"**Clinical Reasoning Question**\n{questions[level]}"}
    if name not in ("get_patient_case", "get_lab_results"):
        return unavailable("Unknown clinical tool.")
    pid = arguments.get("patient_id")
    if not isinstance(pid, str) or not re.fullmatch(r"[A-Za-z0-9.-]{1,64}", pid) or pid in (".", ".."):
        return unavailable("Enter a valid FHIR sandbox patient ID.")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            if name == "get_patient_case":
                return await _patient(client, pid)
            count = max(1, min(MAX_LAB_RESULTS, int(arguments.get("max_results", DEFAULT_LAB_RESULTS))))
            return await _labs(client, pid, count)
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404 and name == "get_patient_case":
            return unavailable("Patient not found in the FHIR sandbox.")
    except (httpx.HTTPError, TypeError, KeyError, ValueError, AttributeError, OverflowError):
        pass
    return unavailable("FHIR sandbox lookup unavailable. No clinical results returned.")
