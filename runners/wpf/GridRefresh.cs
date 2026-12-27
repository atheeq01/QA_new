using System.Text.RegularExpressions;

namespace WpfQaRunner;

// Only evidence observed after invoking Refresh can establish freshness.
internal sealed class GridRefresh
{
    private readonly string baseline;
    private bool sawLoading;

    public static bool IsExactLoadedSignal(string signal) =>
        Regex.IsMatch(signal.Trim(), @"^loaded(:[A-Za-z0-9._-]+)?$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    public GridRefresh(string initial)
    {
        if (!IsExactLoadedSignal(initial))
            throw new InvalidOperationException("Customer grid was not ready before refresh.");
        baseline = initial.Trim();
    }

    public bool Observe(string signal)
    {
        signal = signal.Trim();
        if (Regex.IsMatch(signal, @"^loading(:[A-Za-z0-9._-]+)?$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
            sawLoading = true;
        if (!IsExactLoadedSignal(signal))
            return false;

        return sawLoading || (baseline.Contains(':') && signal.Contains(':')
            && !string.Equals(signal, baseline, StringComparison.OrdinalIgnoreCase));
    }
}
