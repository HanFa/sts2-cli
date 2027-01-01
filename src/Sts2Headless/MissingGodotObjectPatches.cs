using System.Reflection;
using System.Reflection.Emit;
using HarmonyLib;
using MegaCrit.Sts2.Core.Models;

namespace Sts2Headless;

/// <summary>
/// Event code in the game calls straight into Godot objects for presentation: play a sound, shake
/// the screen, swap the portrait, instantiate an effect scene. Headless, those objects do not
/// exist (NGame.Instance and the like are null, scenes do not load), and where the game has no
/// null check the call throws. The rest of the option is then lost: the gold, the next page of
/// options, finishing the event.
///
/// This rewrites every call on a Godot object in the event classes so that a missing object
/// skips the call. A skipped call that returns a value returns that type's default.
/// </summary>
internal static class MissingGodotObjectPatches
{
    public static void Install()
    {
        var harmony = new Harmony("sts2headless.missinggodotobjects");
        var transpiler = new HarmonyMethod(typeof(MissingGodotObjectPatches), nameof(SkipCallsOnMissingObjects));
        var patched = 0;
        foreach (var method in EventMethods().Where(CallsAGodotObject))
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
        Console.Error.WriteLine($"[INFO] Patched {patched} event methods to skip calls on missing Godot objects");
    }

    /// <summary>
    /// Every method of every event the game registers, including the classes the compiler nests
    /// inside an event class for async methods and lambdas: that is where the body of an option
    /// handler ends up. The abstract base classes are not in the game's list and stay as they are.
    /// </summary>
    private static IEnumerable<MethodBase> EventMethods()
    {
        const BindingFlags declaredHere = BindingFlags.DeclaredOnly | BindingFlags.Instance | BindingFlags.Static
                                          | BindingFlags.Public | BindingFlags.NonPublic;
        return AbstractModelSubtypes.All
            .Where(type => typeof(EventModel).IsAssignableFrom(type))
            .SelectMany(WithNestedTypes)
            .SelectMany(type => type.GetMethods(declaredHere))
            .Where(method => method.GetMethodBody() != null && !method.ContainsGenericParameters);
    }

    private static IEnumerable<Type> WithNestedTypes(Type type) =>
        type.GetNestedTypes(BindingFlags.Public | BindingFlags.NonPublic).SelectMany(WithNestedTypes).Prepend(type);

    private static bool CallsAGodotObject(MethodBase method)
    {
        try
        {
            return PatchProcessor.GetOriginalInstructions(method).Any(IsCallOnAGodotObject);
        }
        catch (Exception)
        {
            return false;  // uses a Godot member the stubs lack: cannot be read, so cannot be patched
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
