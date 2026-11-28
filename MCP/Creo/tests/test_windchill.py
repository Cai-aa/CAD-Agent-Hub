"""Check Windchill request contracts and CAD identity before local export."""

import tempfile
import unittest
from pathlib import Path
from threading import RLock
from unittest.mock import Mock, patch

import httpx

from creo_mcp import windchill, windchill_workflows
from creo_mcp.creoson import CreosonError


PART = "OR:wt.part.WTPart:42"
MODEL = "sample.prt"


class WindchillTests(unittest.TestCase):
    def test_search_escapes_odata_literal(self):
        def respond(request):
            self.assertEqual(request.url.path, "/Windchill/servlet/odata/ProdMgmt/Parts")
            self.assertEqual(request.url.params["$filter"], "contains(Number,'O''Ring') or contains(Name,'O''Ring')")
            self.assertEqual(request.url.params["$top"], "5")
            return httpx.Response(200, json={"value": [{"ID": PART}]})

        with patch.object(windchill, "_client", return_value=self.client(respond)):
            result = windchill.execute("creo_windchill_search_parts", {"query": "O'Ring", "limit": 5})
        self.assertEqual(result["value"][0]["ID"], PART)

    def test_bom_uses_same_authenticated_session_and_nonce(self):
        def respond(request):
            if request.method == "GET":
                self.assertTrue(request.url.path.endswith("/PTC/GetCSRFToken()"))
                return httpx.Response(200, json={"NonceKey": "CSRF_NONCE", "NonceValue": "fixture"},
                                      headers={"Set-Cookie": "session=fixture; Path=/"})
            self.assertTrue(request.url.path.endswith(f"/Parts('{PART}')/PTC.ProdMgmt.GetPartStructure"))
            self.assertEqual(request.url.params["$expand"], "Components($levels=2)")
            self.assertEqual(request.headers["CSRF_NONCE"], "fixture")
            self.assertEqual(request.headers["Cookie"], "session=fixture")
            return httpx.Response(200, json={"PartId": PART, "Components": []})

        with patch.object(windchill, "_client", return_value=self.client(respond)):
            self.assertEqual(windchill.execute("creo_windchill_get_bom", {"part_oid": PART, "depth": 2})["PartId"], PART)

    def test_exports_only_after_local_cad_identity_matches(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work).resolve()
            (path / f"{MODEL}.1").write_bytes(b"fixture")
            creoson = Mock(transaction=RLock())
            creoson.call.return_value = {"file": MODEL, "dirname": str(path)}
            doc = {"FileName": MODEL, "ID": "OR:wt.epm.EPMDocument:47"}
            part = {"PartDocAssociations": [{"RelatedCADDoc": doc}]}
            with patch.object(windchill, "cad_associations", return_value=part):
                with patch.object(windchill_workflows.operations, "open_model", return_value={"write_accepted": True}):
                    with patch.object(windchill_workflows.operations, "export_file", return_value={"file_verified": True}) as export:
                        arguments = {"part_oid": PART, "model_directory": str(path), "destination": str(path / "sample.stp")}
                        result = windchill_workflows.execute(creoson, "creo_windchill_export_creo_step", arguments)
                        self.assertTrue(result["export"]["file_verified"])
                        creoson.call.return_value["dirname"] = str(path.parent)
                        with self.assertRaises(CreosonError):
                            windchill_workflows.execute(creoson, "creo_windchill_export_creo_step", arguments)
                        export.assert_called_once()

    @staticmethod
    def client(respond):
        return httpx.Client(base_url="https://windchill.example/Windchill/servlet/odata/",
                            transport=httpx.MockTransport(respond))
