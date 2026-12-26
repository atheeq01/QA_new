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
