"""Synthetic FHIR responses and in-process MCP dispatch, without live services."""
from contextlib import asynccontextmanager
import unittest
from unittest.mock import patch

import httpx


def observation(subject, label, **fields):
    return {"resource": {
        "resourceType": "Observation", "subject": {"reference": subject},
        "code": {"text": label}, **fields,
    }}


class ClinicalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.send = self.enterContext(patch("httpx.AsyncClient.send", side_effect=AssertionError))
        import clinical
        self.run_tool = clinical.run_tool

    def respond(self, **response):
        self.send.side_effect = lambda request, **kw: httpx.Response(request=request, **response)

    async def test_bad_fhir_payloads_fail_closed(self):
        for response in [
            {"content": b"not-json"},
            {"json": {"resourceType": "OperationOutcome"}},
            {"json": {"resourceType": "Bundle", "entry": [{"resource": None}]}},
            {"json": {"resourceType": "Bundle", "entry": [
                observation("Patient/demo", "partial", valueQuantity={"value": 47}), {},
            ]}},
        ]:
            with self.subTest(response=response):
                self.respond(status_code=200, **response)
                result = await self.run_tool("get_lab_results", {"patient_id": "demo"})
                self.assertFalse(result["available"])
                self.assertIn("No clinical results returned", result["result"])
                self.assertNotIn("47", result["result"])

    async def test_missing_measurements_are_not_interpreted_as_zero(self):
        missing = [
            observation("Patient/demo", "absent"),
            observation("Patient/demo", "null", valueQuantity={"value": None}),
        ]
        self.respond(status_code=200, json={"resourceType": "Bundle", "entry": missing})
        result = await self.run_tool("get_lab_results", {"patient_id": "demo"})
        self.assertFalse(result["available"])
        self.assertIn("No laboratory measurements", result["result"])

        zero = observation("Patient/demo", "present", valueQuantity={"value": 0, "unit": "unit"})
        other = observation("Patient/other", "foreign", valueQuantity={"value": 99})
        self.respond(status_code=200, json={"resourceType": "Bundle", "entry": missing + [other, zero]})
        result = await self.run_tool("get_lab_results", {"patient_id": "demo"})
        self.assertTrue(result["available"])
        self.assertIn("present: 0 unit", result["result"])
        for label in ("absent", "null", "foreign", "99"):
            self.assertNotIn(label, result["result"])

    async def test_patient_records_require_matching_subject_and_resource_type(self):
        def reply(request, **kw):
            kind = request.url.path.split("/")[-1]
            if kind == "demo":
                data = {"resourceType": "Patient", "id": "demo"}
            else:
                subject = {"reference": "Patient/demo"}
                entries = [
                    {"resourceType": kind, "subject": subject},
                    {"resourceType": "Observation", "subject": subject,
                     "code": {"text": "wrong type"}},
                    {"resourceType": kind, "subject": {"reference": "Patient/other"},
                     "code": {"text": "foreign"}},
                ]
                if kind == "Condition":
                    entries.append({"resourceType": kind, "subject": subject,
                                    "code": {"coding": [{"display": "Fixture finding"}]}})
                data = {"resourceType": "Bundle", "entry": [{"resource": r} for r in entries]}
            return httpx.Response(200, request=request, json=data)

        self.send.side_effect = reply
        case = await self.run_tool("get_patient_case", {"patient_id": "demo"})
        self.assertTrue(case["available"])
        self.assertIn("Fixture finding", case["result"])
        self.assertIn("• Not recorded", case["result"])
        self.assertNotIn("foreign", case["result"])
        self.assertNotIn("wrong type", case["result"])

    async def test_unavailable_services_return_no_provider_details(self):
        for tool, status in [("get_lab_results", 404), ("get_patient_case", 503)]:
            with self.subTest(tool=tool):
                self.respond(status_code=status, text="synthetic provider detail")
                result = await self.run_tool(tool, {"patient_id": "demo"})
                self.assertFalse(result["available"])
                self.assertIn("lookup unavailable", result["result"])
                self.assertNotIn("provider detail", result["result"])

    async def test_invalid_patient_ids_never_reach_fhir(self):
        for pid in [None, "", "..", "a/b", "a" * 65]:
            with self.subTest(pid=pid):
                result = await self.run_tool("get_patient_case", {"patient_id": pid})
                self.assertFalse(result["available"])
                self.assertIn("valid FHIR", result["result"])
        self.send.assert_not_awaited()


class MCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.send = self.enterContext(patch("httpx.AsyncClient.send", side_effect=AssertionError))
        import server
        self.server = server

    async def test_lab_requests_match_advertised_limit_and_honor_overrides(self):
        tools = await self.server.list_tools()
        lab = next(tool for tool in tools if tool.name == "get_lab_results")
        default = lab.inputSchema["properties"]["max_results"]["default"]
        self.assertEqual(default, 10)
        # Some providers return a full page even for a smaller requested count.
        entries = [observation("Patient/demo", "Fixture", valueQuantity={"value": i}) for i in range(51)]
        self.send.side_effect = lambda request, **kw: httpx.Response(
            200, request=request, json={"resourceType": "Bundle", "entry": entries}
        )
        for requested in (None, 1, 17, 50):
            with self.subTest(requested=requested):
                args = {"patient_id": "demo"}
                if requested is not None:
                    args["max_results"] = requested
                self.send.reset_mock()
                result = await self.server.call_tool("get_lab_results", args)
                self.send.assert_awaited_once()
                params = self.send.await_args.args[0].url.params
                expected = default if requested is None else requested
                self.assertEqual(params["_count"], str(expected))
                self.assertEqual(result[0].text.count("Fixture:"), expected)

    async def test_question_dispatch_falls_back_to_intermediate(self):
        async def question(level):
            content = await self.server.call_tool("get_clinical_question", {
                "patient_summary": "Synthetic case", "difficulty": level,
            })
            self.assertEqual(len(content), 1)
            self.assertEqual(content[0].type, "text")
            return content[0].text

        default = await question("intermediate")
        self.assertIn("differential diagnosis", default)
        self.assertNotEqual(await question("beginner"), default)
        self.assertEqual(await question("unknown"), default)
        self.send.assert_not_awaited()

    async def test_dispatch_sanitizes_unexpected_service_failure(self):
        args = {"patient_id": "demo", "max_results": 2}
        with patch.object(self.server, "run_tool", side_effect=RuntimeError("internal detail")) as run:
            content = await self.server.call_tool("get_lab_results", args)
        run.assert_awaited_once_with("get_lab_results", args)
        self.assertEqual(len(content), 1)
        self.assertEqual(content[0].type, "text")
        self.assertEqual(content[0].text, "Clinical tool unavailable. No results returned.")

    async def test_server_drives_stdio_streams_and_closes_on_failure(self):
        streams = (object(), object())
        closed = False

        @asynccontextmanager
        async def stdio():
            nonlocal closed
            try:
                yield streams
            finally:
                closed = True

        with patch.object(self.server, "stdio_server", stdio), patch.object(
            self.server.app, "run", side_effect=RuntimeError("synthetic disconnect")
        ) as run:
            with self.assertRaisesRegex(RuntimeError, "synthetic disconnect"):
                await self.server.main()
        run.assert_awaited_once()
        self.assertEqual(run.await_args.args[:2], streams)
        self.assertTrue(closed)
