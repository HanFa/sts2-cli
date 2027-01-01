using System.Reflection;
using HarmonyLib;

// Reads the body of every method of every game model, as the runtime must before it can compile
// the method. A body that refers to a member that does not exist cannot be read, and in the game
// the first call to such a method throws.
internal static class ModelMethods
{
    public static object FindUnreadable(Assembly game)
    {
        const BindingFlags declaredHere = BindingFlags.DeclaredOnly | BindingFlags.Instance | BindingFlags.Static
                                          | BindingFlags.Public | BindingFlags.NonPublic;
        var models = (IEnumerable<Type>)game.GetType("MegaCrit.Sts2.Core.Models.AbstractModelSubtypes", true)!
            .GetProperty("All", BindingFlags.Static | BindingFlags.Public)!.GetValue(null)!;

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
