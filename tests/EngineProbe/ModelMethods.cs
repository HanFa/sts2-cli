using System.Reflection;
using HarmonyLib;

// Reads the body of every method of every game model, as the runtime must before it can compile
// the method. A body that refers to a member that does not exist cannot be read, and in the game
// the first call to such a method throws.
internal static class ModelMethods
{
    public static object FindUnreadable(Assembly game)
    {
        var models = (IEnumerable<Type>)game.GetType("MegaCrit.Sts2.Core.Models.AbstractModelSubtypes", true)!
            .GetProperty("All", BindingFlags.Static | BindingFlags.Public)!.GetValue(null)!;
        return FindUnreadable(models);
    }

    /// <summary>The same for what a player can do at a rest site. These are not models.</summary>
    public static object FindUnreadableRestSiteOptions(Assembly game)
    {
        var option = game.GetType("MegaCrit.Sts2.Core.Entities.RestSite.RestSiteOption", true)!;
        return FindUnreadable(LoadableTypes(game).Where(type => option.IsAssignableFrom(type)));
    }

    /// <summary>
    /// The same for the commands models are written with (CardPileCmd, CreatureCmd, ...). Some of them only
    /// ever run with several players: giving a card to another player, for one.
    /// </summary>
    public static object FindUnreadableCommands(Assembly game) =>
        FindUnreadable(LoadableTypes(game).Where(type => type.Namespace == "MegaCrit.Sts2.Core.Commands" && !type.IsNested));

    // Some of the game's types are its screens, which need the real Godot and do not load here.
    private static IEnumerable<Type> LoadableTypes(Assembly game)
    {
        try { return game.GetTypes(); }
        catch (ReflectionTypeLoadException ex) { return ex.Types.Where(type => type != null)!; }
    }

    private static object FindUnreadable(IEnumerable<Type> models)
    {
        const BindingFlags declaredHere = BindingFlags.DeclaredOnly | BindingFlags.Instance | BindingFlags.Static
                                          | BindingFlags.Public | BindingFlags.NonPublic;
        var unreadable = new SortedSet<string>();
        foreach (var type in models.SelectMany(WithBaseTypes).Distinct().SelectMany(WithNestedTypes))
        {
            var methods = type.GetMethods(declaredHere).Cast<MethodBase>().Concat(type.GetConstructors(declaredHere));
            foreach (var method in methods.Where(m => m.GetMethodBody() != null && !m.ContainsGenericParameters))
            {
                try
                {
                    PatchProcessor.GetOriginalInstructions(method);
                }
                catch (Exception ex)
                {
                    unreadable.Add($"{type.FullName}.{method.Name}: {ex.Message}");
                }
            }
        }
        return new { unreadable };
    }

    private static IEnumerable<Type> WithBaseTypes(Type type)
    {
        for (var current = type; current != null && current != typeof(object); current = current.BaseType)
            yield return current;
    }

    private static IEnumerable<Type> WithNestedTypes(Type type) =>
        type.GetNestedTypes(BindingFlags.Public | BindingFlags.NonPublic).SelectMany(WithNestedTypes).Prepend(type);
}
