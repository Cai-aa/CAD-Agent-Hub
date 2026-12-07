using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Runtime.CompilerServices;
using Autodesk.AutoCAD.Runtime;
using Application = Autodesk.AutoCAD.ApplicationServices.Core.Application;

[assembly: ExtensionApplication(typeof(CadAgentHub.AutoCAD.EntryPoint))]
[assembly: CommandClass(typeof(CadAgentHub.AutoCAD.EntryPoint))]
[assembly: InternalsVisibleTo("AutoCAD.Agent.TestHost")]

namespace CadAgentHub.AutoCAD
{
    public sealed class EntryPoint : IExtensionApplication
    {
        private static PipeBridge bridge;
        private static System.Windows.Forms.Timer dispatchTimer;

        public void Initialize()
        {
            using (var process = Process.GetCurrentProcess())
            {
                bridge = new PipeBridge(process.Id);
                if (process.ProcessName.Equals("acad", StringComparison.OrdinalIgnoreCase))
                {
                    dispatchTimer = new System.Windows.Forms.Timer { Interval = 100 };
                    dispatchTimer.Tick += OnIdle;
                    dispatchTimer.Start();
                }
                else
                {
                    Application.Idle += OnIdle;
                }
            }
        }

        public void Terminate()
        {
            Application.Idle -= OnIdle;
            dispatchTimer?.Dispose();
            dispatchTimer = null;
            bridge?.Dispose();
            bridge = null;
        }

        private static void OnIdle(object sender, EventArgs args)
        {
            var document = Application.DocumentManager.MdiActiveDocument;
            if (document != null && !document.Editor.IsQuiescent)
                return;
            DispatchPending();
        }

        internal static void DispatchPending() => bridge?.DispatchPending();

        [CommandMethod("CADAGENTSTATUS")]
        public static void Status()
        {
            var editor = Application.DocumentManager.MdiActiveDocument?.Editor;
            editor?.WriteMessage($"\nCAD Agent Hub AutoCAD MCP 0.1.0 | {bridge?.Status ?? "inactive"}\n");
        }
    }

    internal sealed class RequestError : System.Exception
    {
        internal string Code { get; }

        internal RequestError(string code, string message) : base(message)
        {
            Code = code;
        }
    }

    internal sealed class PipeBridge : IDisposable
    {
        private const int MaxBytes = 1024 * 1024;
        private static readonly Encoding Utf8 = new UTF8Encoding(false, true);
        private readonly NamedPipeServerStream pipe;
        private readonly CancellationTokenSource shutdown = new CancellationTokenSource();
        private Work pending;
        private readonly Task listener;
        private readonly int pid;
        private readonly string pipeName;

        internal string Status => listener.IsFaulted
            ? listener.Exception.GetBaseException().Message
            : listener.IsCompleted ? "stopped" : pipeName;

        internal PipeBridge(int pid)
        {
            this.pid = pid;
            pipeName = "CadAgentHub.AutoCAD.v1." + pid;
            var security = new PipeSecurity();
            using (var identity = WindowsIdentity.GetCurrent())
            {
                security.AddAccessRule(new PipeAccessRule(identity.User, PipeAccessRights.FullControl,
                    AccessControlType.Allow));
            }
            security.AddAccessRule(new PipeAccessRule(
                new SecurityIdentifier(WellKnownSidType.NetworkSid, null), PipeAccessRights.FullControl,
                AccessControlType.Deny));
            pipe = new NamedPipeServerStream(pipeName, PipeDirection.InOut, 1,
                PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 8192, 8192, security);
            listener = Task.Run(() => Listen(shutdown.Token));
        }

        public void Dispose()
        {
            shutdown.Cancel();
            pipe.Dispose();
            Interlocked.Exchange(ref pending, null)?.Expire("BRIDGE_STOPPED", "AutoCAD is closing the bridge.");
            listener.ContinueWith(task =>
            {
                if (task.IsFaulted) Trace.WriteLine(task.Exception);
                shutdown.Dispose();
            }, TaskScheduler.Default);
        }

        internal void DispatchPending()
        {
            Interlocked.Exchange(ref pending, null)?.Run(pid);
        }

        private async Task Listen(CancellationToken token)
        {
            var json = new JavaScriptSerializer { MaxJsonLength = MaxBytes, RecursionLimit = 24 };
            while (!token.IsCancellationRequested)
            {
                var accepted = false;
                try
                {
                    await pipe.WaitForConnectionAsync(token).ConfigureAwait(false);
                    accepted = true;
                    await Reply(json, token).ConfigureAwait(false);
                }
                catch (OperationCanceledException) when (token.IsCancellationRequested) { return; }
                catch (ObjectDisposedException) when (token.IsCancellationRequested) { return; }
                catch (IOException) when (!token.IsCancellationRequested)
                {
                    // A client can disconnect independently of the AutoCAD session.
                }
                finally
                {
                    if (accepted && !token.IsCancellationRequested)
                    {
                        try { pipe.Disconnect(); }
                        catch (ObjectDisposedException) when (token.IsCancellationRequested) { }
                    }
                }
            }
        }

        private async Task Reply(JavaScriptSerializer json, CancellationToken token)
        {
            object response;
            try
            {
                string message;
                using (var readTimeout = CancellationTokenSource.CreateLinkedTokenSource(token))
                {
                    readTimeout.CancelAfter(TimeSpan.FromSeconds(5));
                    message = await ReadLine(readTimeout.Token).ConfigureAwait(false);
                }
                var request = json.DeserializeObject(message) as Dictionary<string, object>;
                if (request == null || !request.TryGetValue("method", out var methodValue)
                    || !(methodValue is string method) || !request.TryGetValue("args", out var argValue)
                    || !(argValue is Dictionary<string, object> args))
                    throw new RequestError("INVALID_REQUEST", "Expected a method name and argument object.");

                var work = new Work(method, args);
                Interlocked.Exchange(ref pending, work);
                using (var queueTimeout = CancellationTokenSource.CreateLinkedTokenSource(token))
                {
                    var expiration = Task.Delay(TimeSpan.FromSeconds(20), queueTimeout.Token);
                    if (await Task.WhenAny(work.Result.Task, expiration).ConfigureAwait(false) == expiration)
                    {
                        work.Expire("AUTOCAD_BUSY", "AutoCAD did not become idle. End the current command and try again.");
                        Interlocked.CompareExchange(ref pending, null, work);
                    }
                    queueTimeout.Cancel();
                }
                response = await work.Result.Task.ConfigureAwait(false);
            }
            catch (RequestError error) { response = Failure(error.Code, error.Message); }
            catch (ArgumentException) { response = Failure("INVALID_REQUEST", "Expected UTF-8 JSON."); }
            catch (InvalidOperationException) { response = Failure("INVALID_REQUEST", "Malformed or deeply nested JSON."); }
            catch (OperationCanceledException) when (!token.IsCancellationRequested)
            {
                response = Failure("READ_TIMEOUT", "The request was not received in time.");
            }

            byte[] output;
            try
            {
                output = Utf8.GetBytes(json.Serialize(response) + "\n");
            }
            catch (InvalidOperationException)
            {
                output = Utf8.GetBytes(json.Serialize(Failure("RESPONSE_TOO_LARGE", "Reduce the query page size.")) + "\n");
            }
            if (output.Length > MaxBytes)
                output = Utf8.GetBytes(json.Serialize(Failure("RESPONSE_TOO_LARGE", "Reduce the query page size.")) + "\n");
            using (var writeTimeout = CancellationTokenSource.CreateLinkedTokenSource(token))
            {
                writeTimeout.CancelAfter(TimeSpan.FromSeconds(5));
                try
                {
                    await pipe.WriteAsync(output, 0, output.Length, writeTimeout.Token).ConfigureAwait(false);
                    // The client closes after reading the response. Disconnecting sooner can discard buffered data.
                    var closed = new byte[1];
                    await pipe.ReadAsync(closed, 0, closed.Length, writeTimeout.Token).ConfigureAwait(false);
                }
                catch (OperationCanceledException) when (!token.IsCancellationRequested) { }
            }
        }

        private async Task<string> ReadLine(CancellationToken token)
        {
            using (var payload = new MemoryStream())
            {
                var buffer = new byte[8192];
                while (true)
                {
                    var count = await pipe.ReadAsync(buffer, 0, buffer.Length, token).ConfigureAwait(false);
                    if (count == 0)
                        throw new IOException("The client disconnected.");
                    var newline = Array.IndexOf(buffer, (byte)10, 0, count);
                    var length = newline < 0 ? count : newline;
                    if (payload.Length + length > MaxBytes)
                        throw new RequestError("REQUEST_TOO_LARGE", "Requests must be at most 1 MiB.");
                    payload.Write(buffer, 0, length);
                    if (newline >= 0)
                        return Utf8.GetString(payload.ToArray());
                }
            }
        }

        private static object Failure(string code, string message) => new { ok = false, error = new { code, message } };

        private sealed class Work
        {
            private readonly string method;
            private readonly Dictionary<string, object> args;
            private int claimed;
            internal readonly TaskCompletionSource<object> Result =
                new TaskCompletionSource<object>(TaskCreationOptions.RunContinuationsAsynchronously);

            internal Work(string method, Dictionary<string, object> args)
            {
                this.method = method;
                this.args = args;
            }

            internal void Expire(string code, string message)
            {
                if (Interlocked.Exchange(ref claimed, 1) == 0)
                    Result.SetResult(Failure(code, message));
            }

            internal void Run(int pid)
            {
                if (Interlocked.Exchange(ref claimed, 1) != 0)
                    return;
                try { Result.SetResult(new { ok = true, result = Drawing.Execute(method, args, pid) }); }
                catch (RequestError error) { Result.SetResult(Failure(error.Code, error.Message)); }
                catch (Autodesk.AutoCAD.Runtime.Exception error)
                {
                    Result.SetResult(Failure("AUTOCAD_ERROR", $"{error.ErrorStatus}: {error.Message}"));
                }
                catch (System.Exception error)
                {
                    Result.SetResult(Failure("HOST_ERROR", error.Message));
                }
            }
        }
    }
}
