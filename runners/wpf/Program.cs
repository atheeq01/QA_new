using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using FlaUI.Core;
using FlaUI.Core.AutomationElements;
using FlaUI.Core.Capturing;
using FlaUI.Core.Definitions;
using FlaUI.Core.Tools;
using FlaUI.UIA3;

namespace WpfQaRunner;

public record StepDto(string Action, string Target, string Value = "");
public record CheckDto(string Type, string Target, string EqualsValue);
public record CaseDto(string Id, string Title, string Requirement, List<StepDto> Steps, List<CheckDto> Checks);
public record ControlDto(string Id, string Name, string Type, bool Enabled);

public class Program
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        PropertyNameCaseInsensitive = true,
        WriteIndented = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull
    };

    public static int Main(string[] args)
    {
        try
        {
            var mode = args.FirstOrDefault() ?? "";
            var map = ParseArgs(args.Skip(1).ToArray());
            var timeoutMs = map.TryGetValue("--timeout", out var t) && int.TryParse(t, out var ms) ? ms : 15000;

            if (mode == "--inspect")
            {
                var appTarget = map.GetValueOrDefault("--app", "");
                return RunInspect(appTarget, timeoutMs);
            }
            if (mode == "--run")
            {
                var casePath = map.GetValueOrDefault("--case", "");
                var outPath = map.GetValueOrDefault("--out", "");
                var screenshotPath = map.GetValueOrDefault("--screenshot", "");
                var appTarget = map.GetValueOrDefault("--app", "");
                return RunCase(casePath, outPath, screenshotPath, appTarget, timeoutMs);
            }

            Console.Error.WriteLine("Usage: WpfQaRunner --inspect --app <path> | --run --case <json> --out <json> --screenshot <png> [--app <path>]");
            return 2;
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private static int RunInspect(string appTarget, int timeoutMs)
    {
        using var automation = new UIA3Automation();
        var app = AttachOrLaunch(appTarget);
        var window = app.GetMainWindow(automation, TimeSpan.FromMilliseconds(timeoutMs))
            ?? throw new TimeoutException("Main window not found within timeout.");

        var controls = new List<ControlDto>();
        foreach (var el in window.FindAllDescendants())
        {
            var aid = el.Properties.AutomationId.ValueOrDefault;
            var name = el.Properties.Name.ValueOrDefault ?? "";
            if (string.IsNullOrWhiteSpace(aid) && string.IsNullOrWhiteSpace(name))
                continue;
            controls.Add(new ControlDto(
                Id: string.IsNullOrWhiteSpace(aid) ? name : aid,
                Name: string.IsNullOrWhiteSpace(name) ? aid : name,
                Type: el.ControlType.ToString(),
                Enabled: el.IsEnabled
            ));
        }

        Console.WriteLine(JsonSerializer.Serialize(controls, JsonOpts));
        return 0;
    }

    private static int RunCase(string casePath, string outPath, string screenshotPath, string appOverride, int timeoutMs)
    {
        var raw = File.ReadAllText(casePath);
        using var doc = JsonDocument.Parse(raw);
        var root = doc.RootElement;
        var caseId = root.GetProperty("id").GetString() ?? "UNKNOWN";
        var appTarget = !string.IsNullOrWhiteSpace(appOverride)
            ? appOverride
            : (root.TryGetProperty("appPath", out var ap) ? ap.GetString() ?? "" : "");
        var steps = root.GetProperty("steps").EnumerateArray().ToList();
        var checks = root.GetProperty("checks").EnumerateArray().ToList();

        var stepLogs = new List<object>();
        using var automation = new UIA3Automation();
        Application? app = null;
        Window? window = null;

        try
        {
            app = AttachOrLaunch(appTarget);
            window = app.GetMainWindow(automation, TimeSpan.FromMilliseconds(timeoutMs))
                ?? throw new TimeoutException("Main window not found.");

            foreach (var step in steps)
            {
                var action = step.GetProperty("action").GetString() ?? "";
                var target = step.GetProperty("target").GetString() ?? "";
                var value = step.TryGetProperty("value", out var v) ? v.GetString() ?? "" : "";

                if (action == "restart")
                {
                    var oldPid = app.ProcessId;
                    app.Close();
                    WaitForProcessExit(oldPid, timeoutMs);
                    app = AttachOrLaunch(appTarget);
                    window = app.GetMainWindow(automation, TimeSpan.FromMilliseconds(timeoutMs))
                        ?? throw new TimeoutException("Main window not found after restart.");
                    stepLogs.Add(new { action, target, status = "ok", timestamp = DateTime.UtcNow.ToString("HH:mm:ss") });
                    continue;
                }

                // Strictly locate by AutomationId with timeout. Never use screen coordinates.
                var element = Retry.WhileNull(
                    () => window.FindFirstDescendant(cf => cf.ByAutomationId(target)),
                    TimeSpan.FromMilliseconds(timeoutMs)
                ).Result ?? throw new TimeoutException($"Control not found by AutomationId: {target}");

                if (action == "click")
                {
                    element.AsButton()?.Invoke();
                }
                else if (action is "fill" or "clear")
                {
                    var textBox = element.AsTextBox() ?? throw new InvalidOperationException($"{target} is not a TextBox");
                    textBox.Text = action == "clear" ? string.Empty : value;
                }
                else if (action == "select")
                {
                    var combo = element.AsComboBox() ?? throw new InvalidOperationException($"{target} is not a ComboBox");
                    combo.Select(value);
                }
                else
                {
                    throw new InvalidOperationException($"Unsupported action: {action}");
                }

                stepLogs.Add(new { action, target, value, status = "ok", timestamp = DateTime.UtcNow.ToString("HH:mm:ss") });
            }

            var mismatches = new List<string>();
            var observed = new List<string>();
            var checkWait = TimeSpan.FromSeconds(5);

            foreach (var check in checks)
            {
                var type = check.GetProperty("type").GetString() ?? "";
                var target = check.GetProperty("target").GetString() ?? "";
                var equals = check.GetProperty("equals").GetString() ?? "";

                if (type == "page_open")
                {
                    var deadline = DateTime.UtcNow + checkWait;
                    var actual = "";
                    var matched = false;
                    while (true)
                    {
                        actual = window.Title ?? "";
                        if (!string.IsNullOrWhiteSpace(target) && !string.Equals(target, "MainWindow", StringComparison.OrdinalIgnoreCase))
                        {
                            var pageEl = window.FindFirstDescendant(cf => cf.ByAutomationId(target));
                            if (pageEl != null)
                                actual = window.Title ?? pageEl.Name ?? "";
                        }
                        matched = actual.Contains(equals, StringComparison.OrdinalIgnoreCase);
                        if (matched || DateTime.UtcNow >= deadline)
                            break;
                        Thread.Sleep(100);
                    }
                    observed.Add($"page={actual}");
                    if (!matched)
                        mismatches.Add($"Expected page '{equals}', observed '{actual}'.");
                    continue;
                }

                if (type == "visible_text")
                {
                    var deadline = DateTime.UtcNow + checkWait;
                    var actual = "";
                    var expectedTrimmed = equals.Trim();
                    while (true)
                    {
                        var element = window.FindFirstDescendant(cf => cf.ByAutomationId(target));
                        if (element == null && DateTime.UtcNow >= deadline)
                            throw new TimeoutException($"Check control not found: {target}");
                        if (element == null)
                        {
                            Thread.Sleep(100);
                            continue;
                        }
                        actual = ReadElementText(element).Trim();
                        if (string.Equals(actual, expectedTrimmed, StringComparison.Ordinal) || DateTime.UtcNow >= deadline)
                            break;
                        Thread.Sleep(100);
                    }
                    observed.Add($"{target}={actual}");
                    if (!string.Equals(actual, expectedTrimmed, StringComparison.Ordinal))
                        mismatches.Add($"Expected '{equals}' in {target}, observed '{actual}'.");
                }
                else if (type == "record_in_list")
                {
                    var deadline = DateTime.UtcNow + checkWait;
                    var found = false;
                    while (true)
                    {
                        var element = window.FindFirstDescendant(cf => cf.ByAutomationId(target));
                        if (element == null && DateTime.UtcNow >= deadline)
                            throw new TimeoutException($"Check control not found: {target}");
                        if (element == null)
                        {
                            Thread.Sleep(100);
                            continue;
                        }
                        var rows = element.FindAllDescendants().Select(ReadElementText).Where(n => !string.IsNullOrEmpty(n)).ToList();
                        found = rows.Any(r => r.Contains(equals, StringComparison.OrdinalIgnoreCase));
                        if (found || DateTime.UtcNow >= deadline)
                            break;
                        Thread.Sleep(100);
                    }
                    observed.Add($"{target} contains '{equals}'={found}");
                    if (!found)
                        mismatches.Add($"Expected '{equals}' in list {target}, but it was not found.");
                }
                else if (type == "record_not_in_list")
                {
                    var timer = Stopwatch.StartNew();
                    var initial = "";
                    while (timer.Elapsed < checkWait)
                    {
                        var grid = window.FindFirstDescendant(cf => cf.ByAutomationId(target));
                        initial = grid?.Properties.ItemStatus.ValueOrDefault ?? "";
                        if (GridRefresh.IsExactLoadedSignal(initial))
                            break;
                        Thread.Sleep(100);
                    }
                    var refresh = new GridRefresh(initial);
                    var refreshBtn = window.FindFirstDescendant(cf => cf.ByAutomationId("RefreshButton"))
                        ?? window.FindFirstDescendant(cf => cf.ByAutomationId("ReloadButton"))
                        ?? throw new TimeoutException("Cannot refresh list: RefreshButton/ReloadButton not found.");
                    refreshBtn.AsButton().Invoke();

                    List<string>? rows = null;
                    while (timer.Elapsed < checkWait)
                    {
                        var grid = window.FindFirstDescendant(cf => cf.ByAutomationId(target));
                        if (grid != null && refresh.Observe(grid.Properties.ItemStatus.ValueOrDefault ?? ""))
                        {
                            rows = grid.FindAllDescendants().Select(ReadElementText).ToList();
                            break;
                        }
                        Thread.Sleep(100);
                    }
                    if (rows == null)
                        throw new TimeoutException($"List control {target} did not confirm fresh loading after refresh.");
                    var found = rows.Any(r => r.Contains(equals, StringComparison.OrdinalIgnoreCase));
                    observed.Add($"{target} contains '{equals}'={found}");
                    if (found)
                        mismatches.Add($"Expected '{equals}' not to be in list {target}, but it was found.");
                }
                else
                {
                    throw new InvalidOperationException($"Unsupported check type: {type}");
                }
            }

            if (!string.IsNullOrWhiteSpace(screenshotPath))
            {
                var img = Capture.Element(window);
                img.ToFile(screenshotPath);
            }

            var status = mismatches.Count == 0 ? "PASS" : "FAIL";
            var result = new
            {
                caseId,
                status,
                observed = string.Join("; ", observed),
                summary = mismatches.Count == 0 ? "All checks matched." : string.Join(" ", mismatches),
                stepsLog = stepLogs
            };
            File.WriteAllText(outPath, JsonSerializer.Serialize(result, JsonOpts));
            return status == "PASS" ? 0 : 1;
        }
        catch (Exception ex)
        {
            var result = new
            {
                caseId,
                status = "BLOCKED",
                observed = ex.Message,
                summary = $"Runner blocked: {ex.Message}",
                stepsLog = stepLogs
            };
            File.WriteAllText(outPath, JsonSerializer.Serialize(result, JsonOpts));
            return 2;
        }
    }

    private static string ReadElementText(AutomationElement element)
    {
        try
        {
            if (element.Patterns.Value.IsSupported && element.Patterns.Value.Pattern.Value.ValueOrDefault is string val && !string.IsNullOrEmpty(val))
                return val;
        }
        catch { /* ignore unsupported value pattern */ }
        return element.AsLabel()?.Text ?? element.AsTextBox()?.Text ?? element.Name ?? "";
    }

    private static void WaitForProcessExit(int pid, int timeoutMs)
    {
        try
        {
            using var proc = Process.GetProcessById(pid);
            if (!proc.WaitForExit(timeoutMs))
                throw new TimeoutException($"Previous app process ({pid}) did not exit within {timeoutMs}ms.");
        }
        catch (ArgumentException)
        {
            // Process already exited.
        }
    }

    private static Application AttachOrLaunch(string target)
    {
        if (File.Exists(target))
            return Application.Launch(target);
        var proc = Process.GetProcessesByName(target).FirstOrDefault()
            ?? throw new FileNotFoundException($"App executable or running process not found: {target}");
        return Application.Attach(proc);
    }

    private static Dictionary<string, string> ParseArgs(string[] args)
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < args.Length - 1; i += 2)
        {
            if (args[i].StartsWith("--"))
                map[args[i]] = args[i + 1];
        }
        return map;
    }
}
