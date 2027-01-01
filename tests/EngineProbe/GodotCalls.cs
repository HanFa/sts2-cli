using System.Reflection;
using HarmonyLib;

// Stand-in for game code that calls a Godot object, run through the adapter's rewrite of such calls:
// once with the object present, once with it missing.
internal static class GodotCalls
{
    public sealed class Lamp : Godot.Node
    {
        public int Brightness;
        public void Set(int brightness) => Brightness = brightness;
        public int Dim(int by, string why) => Brightness -= by + why.Length;
        public string Describe() => $"lamp at {Brightness}";
        public Spot Where() => new(Brightness, 2, 3);
    }

    public record struct Spot(long X, long Y, long Z);

    public static string UseLamp(Lamp lamp, bool bright)
    {
        lamp.Set(bright ? 10 : 5);  // the two branches meet on the call itself
        var left = lamp.Dim(2, "x");
        return $"{left}, {lamp.Describe()}, {lamp.Where()}";
    }

    public static object Run(Assembly adapter)
    {
        var rewrite = adapter.GetType("Sts2Headless.MissingGodotObjectPatches", true)!
            .GetMethod("SkipCallsOnMissingObjects", BindingFlags.Static | BindingFlags.NonPublic)!;
        new Harmony("tests.missing-godot-objects").Patch(
            typeof(GodotCalls).GetMethod(nameof(UseLamp))!, transpiler: new HarmonyMethod(rewrite));

        return new { bright = UseLamp(new Lamp(), true), dim = UseLamp(new Lamp(), false), missing = UseLamp(null!, true) };
    }
}
