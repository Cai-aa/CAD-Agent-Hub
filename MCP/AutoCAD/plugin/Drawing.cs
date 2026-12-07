using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.CompilerServices;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Application = Autodesk.AutoCAD.ApplicationServices.Core.Application;

namespace CadAgentHub.AutoCAD
{
    internal static class Drawing
    {
        private sealed class Identity { internal readonly string Id = Guid.NewGuid().ToString("N"); }
        private static readonly ConditionalWeakTable<Document, Identity> Ids =
            new ConditionalWeakTable<Document, Identity>();

        internal static object Execute(string method, Dictionary<string, object> args, int pid)
        {
            var document = Application.DocumentManager.MdiActiveDocument;
            if (method == "status" && document == null)
                return new { pid, bridge_version = "0.1.0", acadver = AcadVersion(), document = (object)null };
            if (document == null)
                throw new RequestError("NO_ACTIVE_DRAWING", "Open or create a drawing in AutoCAD.");
            var id = Ids.GetValue(document, ignored => new Identity()).Id;
            if (method != "status" && Text(args, "drawing_id") != id)
                throw new RequestError("DRAWING_CHANGED", "The active drawing has changed. Call autocad_status.");

            var db = document.Database;
            using (document.LockDocument())
            {
                switch (method)
                {
                    case "status":
                        return new
                        {
                            pid,
                            bridge_version = "0.1.0",
                            acadver = AcadVersion(),
                            document = new
                            {
                                drawing_id = id,
                                name = document.Name,
                                read_only = document.IsReadOnly,
                                insunits = (int)db.Insunits,
                                insertion_units = db.Insunits.ToString(),
                                coordinate_system = "WCS",
                                space = "ModelSpace"
                            }
                        };
                    case "inspect":
                        return Inspect(db, id, args);
                    case "draw":
                        if (document.IsReadOnly)
                            throw new RequestError("DRAWING_READ_ONLY", "The active drawing is read-only.");
                        return Draw(db, id, args);
                    case "save_copy":
                        return SaveCopy(db, id, Text(args, "path"));
                    default:
                        throw new RequestError("UNKNOWN_METHOD", "Unknown AutoCAD bridge method.");
                }
            }
        }

        private static string AcadVersion()
            => Convert.ToString(Application.GetSystemVariable("ACADVER"), CultureInfo.InvariantCulture);

        private static BlockTableRecord ModelSpace(Database db, Transaction transaction, OpenMode mode)
        {
            var blocks = (BlockTable)transaction.GetObject(db.BlockTableId, OpenMode.ForRead);
            return (BlockTableRecord)transaction.GetObject(blocks[BlockTableRecord.ModelSpace], mode);
        }

        private static object Inspect(Database db, string drawingId, Dictionary<string, object> args)
        {
            var offset = Integer(args, "offset", 0, 0, int.MaxValue);
            var limit = Integer(args, "limit", 25, 1, 100);
            var layerFilter = OptionalText(args, "layer");
            var handles = args.ContainsKey("handles") ? Array(args, "handles", 1, 100) : null;
            var entities = new List<object>();
            var layers = new List<string>();
            var missing = new List<string>();
            int? total = null;
            int? nextOffset = null;
            using (var transaction = db.TransactionManager.StartOpenCloseTransaction())
            {
                var model = ModelSpace(db, transaction, OpenMode.ForRead);
                if (handles != null)
                {
                    foreach (var item in handles)
                    {
                        var text = item as string;
                        if (!long.TryParse(text, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture,
                            out var value) || value <= 0)
                            throw Invalid("handles must contain positive hexadecimal AutoCAD handles.");

                        if (db.TryGetObjectId(new Handle(value), out var objectId)
                            && !objectId.IsErased && objectId.ObjectClass.IsDerivedFrom(
                                Autodesk.AutoCAD.Runtime.RXObject.GetClass(typeof(Entity)))
                            && transaction.GetObject(objectId, OpenMode.ForRead) is Entity entity
                            && entity.OwnerId == model.ObjectId)
                            entities.Add(Describe(entity));
                        else
                            missing.Add(text);
                    }
                }
                else
                {
                    var count = 0;
                    foreach (ObjectId objectId in model)
                    {
                        if (objectId.IsErased
                            || !(transaction.GetObject(objectId, OpenMode.ForRead) is Entity entity)
                            || (layerFilter != null && !entity.Layer.Equals(layerFilter, StringComparison.OrdinalIgnoreCase)))
                            continue;
                        if (count >= offset && entities.Count < limit)
                            entities.Add(Describe(entity));
                        count++;
                    }
                    total = count;
                    if (entities.Count != 0 && (long)offset + entities.Count < count)
                        nextOffset = offset + entities.Count;
                }

                if (args.TryGetValue("include_layers", out var include) && include is bool enabled && enabled)
                {
                    var table = (LayerTable)transaction.GetObject(db.LayerTableId, OpenMode.ForRead);
                    foreach (ObjectId layerId in table)
                        layers.Add(((LayerTableRecord)transaction.GetObject(layerId, OpenMode.ForRead)).Name);
                    layers.Sort(StringComparer.OrdinalIgnoreCase);
                }
            }
            return new
            {
                drawing_id = drawingId, entities, total, next_offset = nextOffset,
                missing_handles = missing, layers
            };
        }

        private static object Describe(Entity entity)
        {
            object geometry = null;
            if (entity is Line line)
                geometry = new { start = Coordinates(line.StartPoint), end = Coordinates(line.EndPoint), length = line.Length };
            else if (entity is Circle circle)
                geometry = new { center = Coordinates(circle.Center), radius = circle.Radius, diameter = circle.Diameter, area = circle.Area };
            else if (entity is Polyline polyline)
            {
                const int maxReportVertices = 128;
                var points = new List<object>();
                for (var i = 0; i < Math.Min(maxReportVertices, polyline.NumberOfVertices); i++)
                    points.Add(new { point = Coordinates(polyline.GetPoint3dAt(i)), bulge = polyline.GetBulgeAt(i) });
                double? area = null;
                if (polyline.Closed)
                {
                    try { area = polyline.Area; }
                    catch (Autodesk.AutoCAD.Runtime.Exception) { }
                }
                geometry = new
                {
                    vertices = points, vertex_count = polyline.NumberOfVertices, closed = polyline.Closed,
                    length = polyline.Length, area
                };
            }
            else if (entity is AlignedDimension dimension)
                geometry = new
                {
                    start = Coordinates(dimension.XLine1Point), end = Coordinates(dimension.XLine2Point),
                    dimension_line = Coordinates(dimension.DimLinePoint), measurement = dimension.Measurement
                };

            return new { handle = entity.Handle.ToString(), type = entity.GetRXClass().DxfName, layer = entity.Layer, geometry };
        }

        private static object Draw(Database db, string id, Dictionary<string, object> args)
        {
            var batch = Array(args, "entities", 1, 50);
            var layers = new Dictionary<string, ObjectId>(StringComparer.OrdinalIgnoreCase);
            var created = new List<object>();
            using (var transaction = db.TransactionManager.StartTransaction())
            {
                var model = ModelSpace(db, transaction, OpenMode.ForWrite);
                var table = (LayerTable)transaction.GetObject(db.LayerTableId, OpenMode.ForRead);
                foreach (var spec in batch)
                {
                    var data = spec as Dictionary<string, object> ?? throw Invalid("Each entity must be an object.");
                    var layer = OptionalText(data, "layer");
                    using (var entity = CreateEntity(db, data))
                    {
                        entity.SetDatabaseDefaults(db);
                        if (layer != null)
                        {
                            if (!layers.TryGetValue(layer, out var layerId))
                            {
                                layerId = GetOrCreateLayer(table, transaction, layer);
                                layers.Add(layer, layerId);
                            }
                            entity.LayerId = layerId;
                        }
                        model.AppendEntity(entity);
                        transaction.AddNewlyCreatedDBObject(entity, true);
                        created.Add(new { handle = entity.Handle.ToString(), type = entity.GetRXClass().DxfName, layer = entity.Layer });
                    }
                }
                transaction.Commit();
            }
            return new { drawing_id = id, created };
        }

        private static ObjectId GetOrCreateLayer(LayerTable table, Transaction transaction, string layer)
        {
            SymbolUtilityServices.ValidateSymbolName(layer, false);
            if (table.Has(layer))
                return table[layer];
            if (!table.IsWriteEnabled)
                table.UpgradeOpen();
            using (var record = new LayerTableRecord { Name = layer })
            {
                var id = table.Add(record);
                transaction.AddNewlyCreatedDBObject(record, true);
                return id;
            }
        }

        private static Entity CreateEntity(Database db, Dictionary<string, object> spec)
        {
            switch (Text(spec, "type"))
            {
                case "line":
                    var start = Point(spec, "start");
                    var end = Point(spec, "end");
                    RequireDistinct(start, end);
                    return new Line(start, end);
                case "circle":
                    var radius = Number(Value(spec, "radius"));
                    if (radius <= 0)
                        throw Invalid("Circle radius must be positive.");
                    return new Circle(Point(spec, "center"), Vector3d.ZAxis, radius);
                case "polyline":
                    var close = spec.TryGetValue("closed", out var flag) && flag is bool closed && closed;
                    var source = Array(spec, "vertices", close ? 3 : 2, 128);
                    var points = System.Array.ConvertAll(source, item => ParsePoint(item));
                    for (var i = 1; i < points.Length; i++)
                        RequireDistinct(points[i - 1], points[i]);
                    if (close)
                        RequireDistinct(points[0], points[points.Length - 1]);
                    var polyline = new Polyline(points.Length);
                    try
                    {
                        for (var i = 0; i < points.Length; i++)
                            polyline.AddVertexAt(i, new Point2d(points[i].X, points[i].Y), 0, 0, 0);
                        polyline.Closed = close;
                        return polyline;
                    }
                    catch { polyline.Dispose(); throw; }
                case "aligned_dimension":
                    var first = Point(spec, "start");
                    var second = Point(spec, "end");
                    RequireDistinct(first, second);
                    return new AlignedDimension(first, second, Point(spec, "dimension_line"), "", db.Dimstyle);
                default:
                    throw Invalid("Supported types are line, circle, polyline and aligned_dimension.");
            }
        }

        private static object SaveCopy(Database db, string id, string requestedPath)
        {
            if (!Regex.IsMatch(requestedPath, @"^[a-zA-Z]:[\\/]"))
                throw Invalid("Expected an absolute path on a local drive.");
            var path = Path.GetFullPath(requestedPath);
            if (!Path.GetExtension(path).Equals(".dwg", StringComparison.OrdinalIgnoreCase))
                throw Invalid("The copy must have a .dwg extension.");
            if (File.Exists(path))
                throw new RequestError("FILE_EXISTS", "A drawing already exists at the requested path.");

            var folder = Path.GetDirectoryName(path);
            if (!Directory.Exists(folder))
                throw new RequestError("OUTPUT_DIR_MISSING", "The output directory does not exist.");
            var temporary = Path.Combine(folder, "cadagent-" + Guid.NewGuid().ToString("N") + ".dwg");
            try
            {
                using (var copy = db.Wblock())
                    copy.SaveAs(temporary, DwgVersion.Current);
                try { File.Move(temporary, path); }
                catch (IOException) when (File.Exists(path))
                {
                    throw new RequestError("FILE_EXISTS", "A drawing already exists at the requested path.");
                }
                return new { drawing_id = id, path, bytes = new FileInfo(path).Length };
            }
            finally
            {
                try { File.Delete(temporary); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
            }
        }

        private static RequestError Invalid(string message) => new RequestError("INVALID_ARGUMENT", message);

        private static object Value(Dictionary<string, object> args, string key)
            => args.TryGetValue(key, out var value) ? value : throw Invalid("Missing " + key + ".");

        private static string Text(Dictionary<string, object> args, string key)
            => Value(args, key) is string text && !string.IsNullOrWhiteSpace(text)
                ? text : throw Invalid(key + " must be a non-empty string.");

        private static string OptionalText(Dictionary<string, object> args, string key)
            => args.ContainsKey(key) ? Text(args, key) : null;

        private static object[] Array(Dictionary<string, object> args, string key, int min, int max)
            => Value(args, key) is object[] list && list.Length >= min && list.Length <= max
                ? list : throw Invalid($"{key} must contain {min} to {max} items.");

        private static int Integer(Dictionary<string, object> args, string key, int fallback, int min, int max)
            => !args.TryGetValue(key, out var value) ? fallback
                : value is int integer && integer >= min && integer <= max ? integer
                : throw Invalid($"{key} must be an integer from {min} to {max}.");

        private static double Number(object value)
        {
            if (!(value is int || value is long || value is double || value is decimal))
                throw Invalid("Coordinates and radii must be numbers.");
            var number = Convert.ToDouble(value, CultureInfo.InvariantCulture);
            if (double.IsNaN(number) || double.IsInfinity(number))
                throw Invalid("Coordinates and radii must be finite.");
            return number;
        }

        private static Point3d Point(Dictionary<string, object> args, string key) => ParsePoint(Value(args, key));

        private static Point3d ParsePoint(object value)
            => value is object[] pair && pair.Length == 2
                ? new Point3d(Number(pair[0]), Number(pair[1]), 0)
                : throw Invalid("Points must be [x, y] in the WCS XY plane.");

        private static double[] Coordinates(Point3d point) => new[] { point.X, point.Y, point.Z };

        private static void RequireDistinct(Point3d first, Point3d second)
        {
            if (first.IsEqualTo(second))
                throw Invalid("Consecutive points must be distinct.");
        }
    }
}
