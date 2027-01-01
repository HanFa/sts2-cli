using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using MegaCrit.Sts2.Core.Models;

namespace Sts2Headless;

/// <summary>
/// The game's models (events, monsters, cards, relics, powers...) call straight into Godot
/// objects for presentation: play a sound, shake the screen, swap a portrait, animate the boss
/// background. Headless, those objects do not exist (NGame.Instance, NAudioManager.Instance and
/// the like are null, scenes do not load), and where the game has no null check the call throws.
/// Whatever was running is then cut short: an event option loses its gold and its next page, a
/// card that kills such a monster never reaches the discard pile and the fight does not end.
///
/// This rewrites every call on a Godot object in the model classes so that a missing object
/// skips the call. A skipped call that returns a value returns that type's default.
/// </summary>
internal static class MissingGodotObjectPatches
{
    public static void Install()
    {
        var harmony = new Harmony("sts2headless.missinggodotobjects");
        var transpiler = new HarmonyMethod(typeof(MissingGodotObjectPatches), nameof(SkipCallsOnMissingObjects));
        var patched = 0;
        foreach (var method in MethodsThatMayCallAGodotObject())
        {
            try
            {
                harmony.Patch(method, transpiler: transpiler);
                patched++;
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine($"[WARN] Failed to patch {method.DeclaringType?.FullName}.{method.Name}: {ex.Message}");
            }
        }
        Console.Error.WriteLine($"[INFO] Patched {patched} model methods to skip calls on missing Godot objects");
    }

    /// <summary>
    /// Looked for in every model the game registers. The abstract base classes are not in the
    /// game's list and stay as they are. There are some 15,000 methods to look at, on every
    /// start of the host, so the models are spread over the processor's cores.
    /// </summary>
    private static List<MethodBase> MethodsThatMayCallAGodotObject() =>
        AbstractModelSubtypes.All.AsParallel().AsOrdered()
            .SelectMany(model => MethodsOf(model).Where(MayCallAGodotObject))
            .ToList();

    /// <summary>
    /// Includes the classes the compiler nests inside a model class for async methods and
    /// lambdas: that is where the body of an option handler or a monster's move ends up.
    /// </summary>
    private static IEnumerable<MethodBase> MethodsOf(Type model)
    {
        const BindingFlags declaredHere = BindingFlags.DeclaredOnly | BindingFlags.Instance | BindingFlags.Static
                                          | BindingFlags.Public | BindingFlags.NonPublic;
        return WithNestedTypes(model)
            .SelectMany(type => type.GetMethods(declaredHere))
            .Where(method => !method.ContainsGenericParameters);
    }

    private static IEnumerable<Type> WithNestedTypes(Type type) =>
        type.GetNestedTypes(BindingFlags.Public | BindingFlags.NonPublic).SelectMany(WithNestedTypes).Prepend(type);

    /// <summary>
    /// A quick look at the method's raw bytes for a callvirt followed by a method of a Godot
    /// object. Bytes inside another instruction can look like that too; such a method is then
    /// handed to the rewrite, which reads the instructions properly and finds nothing to change.
    /// </summary>
    private static bool MayCallAGodotObject(MethodBase method)
    {
        var code = method.GetMethodBody()?.GetILAsByteArray();
        if (code == null) return false;
        for (var at = 0; at + 4 < code.Length; at++)
        {
            if (code[at] == OpCodes.Callvirt.Value && IsMethodOfAGodotObject(method.Module, BitConverter.ToInt32(code, at + 1)))
                return true;
        }
        return false;
    }

    private static bool IsMethodOfAGodotObject(Module module, int token)
    {
        try
        {
            return typeof(Godot.GodotObject).IsAssignableFrom(module.ResolveMethod(token)?.DeclaringType);
        }
        catch (Exception)
        {
            return false;  // not a method token after all, or a Godot member the stubs lack
        }
    }

    private static bool IsCallOnAGodotObject(CodeInstruction instruction) =>
        instruction.opcode == OpCodes.Callvirt
        && instruction.operand is MethodInfo { IsStatic: false } method
        && typeof(Godot.GodotObject).IsAssignableFrom(method.DeclaringType)
        && method.GetParameters().All(parameter => !parameter.ParameterType.IsByRef);

    private static IEnumerable<CodeInstruction> SkipCallsOnMissingObjects(IEnumerable<CodeInstruction> instructions, ILGenerator il)
    {
        foreach (var instruction in instructions)
        {
            if (!IsCallOnAGodotObject(instruction))
            {
                yield return instruction;
                continue;
            }
            foreach (var replacement in CallUnlessObjectIsMissing(instruction, il))
                yield return replacement;
        }
    }

    /// <summary>
    /// target.Method(a, b)   becomes   target == null ? default : target.Method(a, b)
    ///
    /// When the call is reached the stack holds the target and, on top of it, the arguments.
    /// So the arguments are moved into locals to get at the target, and moved back for the call.
    /// </summary>
    private static List<CodeInstruction> CallUnlessObjectIsMissing(CodeInstruction call, ILGenerator il)
    {
        var method = (MethodInfo)call.operand;
        var arguments = method.GetParameters().Select(parameter => il.DeclareLocal(parameter.ParameterType)).ToArray();
        var makeTheCall = il.DefineLabel();
        var done = il.DefineLabel();

        var code = new List<CodeInstruction>();
        foreach (var argument in arguments.Reverse())
            code.Add(new CodeInstruction(OpCodes.Stloc, argument));
        code.Add(new CodeInstruction(OpCodes.Dup));
        code.Add(new CodeInstruction(OpCodes.Brtrue, makeTheCall));

        code.Add(new CodeInstruction(OpCodes.Pop));  // the missing target
        if (method.ReturnType != typeof(void))
            code.AddRange(DefaultValue(method.ReturnType, il));
        code.Add(new CodeInstruction(OpCodes.Br, done));

        var firstOfTheCall = code.Count;
        foreach (var argument in arguments)
            code.Add(new CodeInstruction(OpCodes.Ldloc, argument));
        code.Add(new CodeInstruction(call.opcode, call.operand));
        code[firstOfTheCall].labels.Add(makeTheCall);

        code.Add(new CodeInstruction(OpCodes.Nop));
        code[^1].labels.Add(done);

        // Jumps to the original call now land on the first replacement instruction. (No try block
        // can start or end on such a call: it needs its target on the stack, and the stack is empty there.)
        code[0].labels.AddRange(call.labels);
        return code;
    }

    private static IEnumerable<CodeInstruction> DefaultValue(Type type, ILGenerator il)
    {
        if (!type.IsValueType)
        {
            yield return new CodeInstruction(OpCodes.Ldnull);
            yield break;
        }
        var value = il.DeclareLocal(type);
        yield return new CodeInstruction(OpCodes.Ldloca, value);
        yield return new CodeInstruction(OpCodes.Initobj, type);
        yield return new CodeInstruction(OpCodes.Ldloc, value);
    }
}
