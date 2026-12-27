using WpfQaRunner;

static void Verify(string initial, bool expected, params string[] observations)
{
    var refresh = new GridRefresh(initial);
    if (observations.Any(refresh.Observe) != expected)
        throw new Exception($"Unexpected refresh result for {initial} -> {string.Join(" -> ", observations)}");
}

Verify("Loaded", true, "Loaded", "Loading", "Loaded");
Verify("Loaded", false, "Loaded", "Loaded");
Verify("Loaded", false, "Not loaded", "Unloaded", "Loaded");
Verify("Loaded", false, "Loading", "Not loaded");
Verify("Loaded:11", true, "Loaded:12");
Verify("Loaded:11", false, "Loaded:11");
foreach (var initial in new[] { "Loading", "Not loaded", "" })
{
    try
    {
        _ = new GridRefresh(initial);
        throw new Exception($"Invalid baseline accepted: {initial}");
    }
    catch (InvalidOperationException) { }
}
Console.WriteLine("9 grid refresh checks passed.");
