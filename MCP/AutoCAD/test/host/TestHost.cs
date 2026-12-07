using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Threading;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Runtime;
using CadAgentHub.AutoCAD;
using Application = Autodesk.AutoCAD.ApplicationServices.Core.Application;

[assembly: CommandClass(typeof(CadAgentHub.AutoCAD.Tests.TestHost))]

namespace CadAgentHub.AutoCAD.Tests
{
    public static class TestHost
    {
        [CommandMethod("CADAGENTTESTSERVE", CommandFlags.Session)]
        public static void Serve()
        {
            var folder = Environment.GetEnvironmentVariable("AUTOCAD_MCP_TEST_DIR");
            var document = Application.DocumentManager.MdiActiveDocument;
            if (string.IsNullOrWhiteSpace(folder) || document == null)
                throw new InvalidOperationException("The Core Console fixture is required.");
            File.WriteAllText(Path.Combine(folder, "ready"), "ready");
            var timer = Stopwatch.StartNew();
            while (!File.Exists(Path.Combine(folder, "done")) && timer.Elapsed < TimeSpan.FromSeconds(90))
            {
                EntryPoint.DispatchPending();
                Thread.Sleep(25);
            }
            if (!File.Exists(Path.Combine(folder, "done")))
                throw new TimeoutException("MCP test client did not finish.");
            var output = Path.Combine(folder, "four-hole-plate.dwg");
            VerifySavedDrawing(output);
            File.WriteAllText(Path.Combine(folder, "verified"), "Reopened saved DWG and verified native geometry.");
        }

        private static void VerifySavedDrawing(string path)
        {
            using (var database = new Database(false, true))
            {
                database.ReadDwgFile(path, FileOpenMode.OpenForReadAndAllShare, false, null);
                using (var transaction = database.TransactionManager.StartOpenCloseTransaction())
                {
                    var blocks = (BlockTable)transaction.GetObject(database.BlockTableId, OpenMode.ForRead);
                    var model = (BlockTableRecord)transaction.GetObject(blocks[BlockTableRecord.ModelSpace], OpenMode.ForRead);
                    var dimensions = new List<double>();
                    var outlineCount = 0;
                    var holes = new HashSet<string>(StringComparer.Ordinal);
                    var count = 0;
                    foreach (ObjectId id in model)
                    {
                        count++;
                        var item = transaction.GetObject(id, OpenMode.ForRead);
                        if (item is Polyline polyline && polyline.Closed && polyline.Area == 9600 && polyline.Layer == "OUTLINE")
                            outlineCount++;
                        if (item is Circle circle && circle.Diameter == 10 && circle.Layer == "HOLES")
                            holes.Add($"{circle.Center.X:0},{circle.Center.Y:0}");
                        if (item is AlignedDimension dimension && dimension.Layer == "DIM")
                            dimensions.Add(dimension.Measurement);
                    }
                    dimensions.Sort();
                    if ((int)database.Insunits != 4 || count != 7 || outlineCount != 1
                        || !holes.SetEquals(new[] { "15,15", "105,15", "105,65", "15,65" })
                        || dimensions.Count != 2 || Math.Abs(dimensions[0] - 80) >= 1e-8
                        || Math.Abs(dimensions[1] - 120) >= 1e-8)
                        throw new InvalidDataException("The saved drawing differs from the expected four-hole plate.");
                }
            }
        }
    }
}
