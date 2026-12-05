from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from solidworks_mcp.api_lookup import lookup_api
from solidworks_mcp.contracts import ContractError


class ApiLookupTests(unittest.TestCase):
    def test_reads_declaration_from_the_active_version_without_invoking_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            install = Path(directory)
            for filename in ("sldworks.tlb", "swconst.tlb", "swmotionstudy.tlb"):
                (install / filename).touch()
            declaration = SimpleNamespace(memid=42, invkind=1, args=(((26, 11), 2, None),), rettype=(3, 0, None))
            info = SimpleNamespace(GetTypeAttr=lambda: SimpleNamespace(cFuncs=1, cVars=0),
                                   GetFuncDesc=lambda _: declaration, GetNames=lambda _: ("GetErrorCode2", "IsWarning"))
            base = SimpleNamespace(GetLibAttr=lambda: (None, 0, 3, 33, 0, 8))
            core = SimpleNamespace(**vars(base), GetTypeInfoCount=lambda: 1,
                                   GetDocumentation=lambda _: ("IFeature",), GetTypeInfo=lambda _: info)
            blank = SimpleNamespace(**vars(base), GetTypeInfoCount=lambda: 0)
            pythoncom = SimpleNamespace(
                com_error=OSError,
                LoadTypeLib=lambda path: core if Path(path).name == "sldworks.tlb" else blank,
            )
            app = SimpleNamespace(GetExecutablePath=lambda: directory, RevisionNumber=lambda: "33.3.0")
            with patch.dict(sys.modules, {"pythoncom": pythoncom}):
                result = lookup_api(app, "ifeature", "geterrorcode2")
                missing = lookup_api(app, "IFeature", "MissingMember")
                (install / "swmotionstudy.tlb").unlink()
                incomplete = lookup_api(app, "IMotionStudy", "Calculate")

        self.assertEqual(result["status"], "found")
        self.assertFalse(result["runtime_verified"])
        match = result["matches"][0]
        self.assertIn("/2025/", match["official_help_url"])
        self.assertEqual(match["declarations"][0]["return_type"], "VT_I4")
        self.assertEqual(match["declarations"][0]["parameters"], [
            {"name": "IsWarning", "type": "VT_BOOL*", "flags": ["out"]},
        ])
        self.assertEqual(missing["status"], "not_found")
        self.assertEqual(incomplete["status"], "incomplete")

    def test_rejects_paths_as_identifiers(self) -> None:
        with self.assertRaisesRegex(ContractError, "single COM identifier"):
            lookup_api(None, "../sldworks.tlb", "GetErrorCode2")
