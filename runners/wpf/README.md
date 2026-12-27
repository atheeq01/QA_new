# WPF FlaUI Runner

Minimal C# console app using **FlaUI UIA3** to inspect and execute approved multi-step test cases against a WPF ERP screen.

## Requirements (Windows)
- .NET 8 SDK
- NuGet package `FlaUI.UIA3`
- Target WPF controls labeled with `AutomationProperties.AutomationId`

## Build
```powershell
dotnet build runners/wpf/WpfQaRunner.csproj -c Release
```

## Usage
Inspect open screen controls without clicking:
```powershell
dotnet run --project runners/wpf -- --inspect --app "C:\Path\To\ErpApp.exe" --timeout 15000
```

Run one approved case JSON:
```powershell
dotnet run --project runners/wpf -- --run --case case.json --out result.json --screenshot shot.png --timeout 30000
```

- Finds controls strictly by `AutomationId` with retry until timeout (never screen coordinates).
- Outputs `PASS` only when every check is observed, `FAIL` on mismatch, `BLOCKED` on timeout, missing control, or crash.

## Verifying an absent record

The test build must expose a `RefreshButton` or `ReloadButton` and set the grid's UI Automation `ItemStatus` to `Loaded` when its rows are ready. The runner waits for a ready grid before requesting a refresh. It then requires an observed `Loading` → `Loaded` transition or a changed generation, such as `Loaded:41` → `Loaded:42`. Use generations for refreshes too fast for polling. Missing or stale signals produce `BLOCKED`.

Run `dotnet run --project validation/wpf_refresh` from the repository root to check signal handling with .NET 8. Testing the actual controls, screenshots and process restart requires Windows and the target application.
