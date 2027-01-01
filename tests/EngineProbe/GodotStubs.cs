// Calls into the Godot stubs. They stay out of Program.Main, which starts before the stubs can be found.
internal static class GodotStubs
{
    public static Dictionary<string, string> Capitalized(params string[] texts) =>
        texts.ToDictionary(text => text, Godot.StringExtensions.Capitalize);
}
