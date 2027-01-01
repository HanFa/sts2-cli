using System.Text.RegularExpressions;

namespace Godot;

public static class StringExtensions
{
    // Preserve Godot resource/user prefixes rather than using OS path semantics.
    public static string PathJoin(this string instance, string file)
    {
        if (instance.Length == 0) return file;
        if (instance.EndsWith('/') || file.StartsWith('/')) return instance + file;
        return instance + "/" + file;
    }

    // "sceneFile_path" -> "Scene File Path". A word ends at an underscore, at a space, and before
    // a capital that follows a lowercase letter. Godot has further rules for digits and acronyms,
    // left out here: the game only passes ids such as IRONCLAD.
    public static string Capitalize(this string instance)
    {
        var spaced = Regex.Replace(instance, @"(?<=\p{Ll})(?=\p{Lu})", " ").Replace('_', ' ');
        var words = spaced.ToLowerInvariant().Split(' ', StringSplitOptions.RemoveEmptyEntries);
        return string.Join(" ", words.Select(word => char.ToUpperInvariant(word[0]) + word[1..]));
    }
}
