using System;
using System.Collections.Generic;
#if NETFRAMEWORK
using System.Web.Script.Serialization;
#else
using System.Linq;
using System.Text.Json;
#endif

namespace CadAgentHub.AutoCAD
{
    internal sealed class WireJson
    {
        private const int DepthLimit = 24;

#if NETFRAMEWORK
        private readonly JavaScriptSerializer serializer =
            new JavaScriptSerializer { MaxJsonLength = 1024 * 1024, RecursionLimit = DepthLimit };

        internal object Parse(string message) => serializer.DeserializeObject(message);
        internal string Serialize(object response) => serializer.Serialize(response);
#else
        internal object Parse(string message)
        {
            try
            {
                using (var document = JsonDocument.Parse(message, new JsonDocumentOptions { MaxDepth = DepthLimit }))
                    return ConvertValue(document.RootElement);
            }
            catch (JsonException error)
            {
                throw new InvalidOperationException("Invalid JSON request.", error);
            }
        }

        internal string Serialize(object response) => JsonSerializer.Serialize(response);

        // Keep the bridge's dictionary, array and numeric parameter contract across runtimes.
        private static object ConvertValue(JsonElement element)
        {
            switch (element.ValueKind)
            {
                case JsonValueKind.Object:
                    var values = new Dictionary<string, object>(StringComparer.Ordinal);
                    foreach (var property in element.EnumerateObject())
                        values[property.Name] = ConvertValue(property.Value);
                    return values;
                case JsonValueKind.Array:
                    return element.EnumerateArray().Select(ConvertValue).ToArray();
                case JsonValueKind.String:
                    return element.GetString();
                case JsonValueKind.Number:
                    if (element.TryGetInt32(out var integer)) return integer;
                    if (element.TryGetInt64(out var largeInteger)) return largeInteger;
                    if (element.TryGetDecimal(out var precise)) return precise;
                    return element.GetDouble();
                case JsonValueKind.True:
                    return true;
                case JsonValueKind.False:
                    return false;
                default:
                    return null;
            }
        }
#endif
    }
}
